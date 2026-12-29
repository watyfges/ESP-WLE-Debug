"""CMSIS-DAP over TCP + ARM CoreSight MEM-AP / SWD target inspection."""

from __future__ import annotations

import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import Sequence

from .protocol import WLE_DAP_FRAME_SYNC0, WLE_DAP_FRAME_SYNC1, recv_exact

SCB_CPUID = 0xE000ED00
SCB_AIRCR = 0xE000ED0C
DCB_DHCSR = 0xE000EDF0
DCB_DCRSR = 0xE000EDF4
DCB_DCRDR = 0xE000EDF8
DCB_DEMCR = 0xE000EDFC

AP_CSW = 0x00
AP_TAR = 0x04
AP_DRW = 0x0C

DP_IDCODE = 0x00
DP_CTRLSTAT = 0x04
DP_SELECT = 0x08

SWD_CLOCK_AUTO = 0
SWD_AUTO_CLOCK_LADDER: tuple[int, ...] = (1_000_000, 400_000, 100_000, 50_000)

_SWJ_JTAG_TO_SWD_SEQ = (
    bytes((0x12, 136))
    + b"\xFF" * 7
    + b"\x9E\xE7"
    + b"\xFF" * 7
    + b"\x00"
)


class SwdError(RuntimeError):
    """A user-presentable SWD / CMSIS-DAP error."""


@dataclass(slots=True)
class TargetChipInfo:
    detected: bool = False
    dpidr: int = 0
    cpuid: int = 0
    dbgmcu_idcode: int = 0
    dev_id: int = 0
    rev_id: int = 0
    core_name: str = "-"
    chip_family: str = "未检测"
    flash_kb: int = 0
    flash_base: int = 0x08000000
    sram_base: int = 0x20000000
    sram_kb: int = 20
    uid_str: str = "-"
    flm_hint: str = ""
    swd_clock_hz: int = 0
    status_msg: str = "请连接设备后点击「识别芯片」"


@dataclass(frozen=True, slots=True)
class StmChipEntry:
    dev_id: int
    name: str
    flash_size_reg: int
    uid_reg: int
    sram_kb: int
    flm_hint: str


STM_CHIP_TABLE: tuple[StmChipEntry, ...] = (
    # STM32F1 / GD32F1 / AT32F403
    StmChipEntry(0x412, "STM32F10x (小容量 Low-density)", 0x1FFFF7E0, 0x1FFFF7E8, 10, "STM32F10x"),
    StmChipEntry(0x410, "STM32F103x8/xB (中容量 Medium-density)", 0x1FFFF7E0, 0x1FFFF7E8, 20, "STM32F10x_128"),
    StmChipEntry(0x414, "STM32F103xC/xD/xE (大容量 High-density)", 0x1FFFF7E0, 0x1FFFF7E8, 64, "STM32F10x_512"),
    StmChipEntry(0x430, "STM32F103xF/xG (超大容量 XL-density)", 0x1FFFF7E0, 0x1FFFF7E8, 96, "STM32F10x_1024"),
    StmChipEntry(0x418, "STM32F105/107 (互联型 Connectivity)", 0x1FFFF7E0, 0x1FFFF7E8, 64, "STM32F10x_CL"),
    StmChipEntry(0x420, "STM32F100 (超值型 Value Line)", 0x1FFFF7E0, 0x1FFFF7E8, 8, "STM32F10x"),
    StmChipEntry(0x428, "STM32F100 (大容量超值型)", 0x1FFFF7E0, 0x1FFFF7E8, 24, "STM32F10x"),
    # STM32F0
    StmChipEntry(0x444, "STM32F03x / F04x", 0x1FFFF7CC, 0x1FFFF7AC, 4, "STM32F0xx"),
    StmChipEntry(0x440, "STM32F05x / F030x8", 0x1FFFF7CC, 0x1FFFF7AC, 8, "STM32F0xx"),
    StmChipEntry(0x448, "STM32F07x", 0x1FFFF7CC, 0x1FFFF7AC, 16, "STM32F0xx"),
    StmChipEntry(0x442, "STM32F09x / F030xC", 0x1FFFF7CC, 0x1FFFF7AC, 32, "STM32F0xx"),
    # STM32F2 / STM32F4
    StmChipEntry(0x411, "STM32F205/207/215/217", 0x1FFF7A22, 0x1FFF7A10, 128, "STM32F2xx"),
    StmChipEntry(0x413, "STM32F405/407/415/417", 0x1FFF7A22, 0x1FFF7A10, 128, "STM32F4xx"),
    StmChipEntry(0x419, "STM32F427/429/437/439", 0x1FFF7A22, 0x1FFF7A10, 192, "STM32F4xx"),
    StmChipEntry(0x423, "STM32F401xB/xC", 0x1FFF7A22, 0x1FFF7A10, 64, "STM32F4xx"),
    StmChipEntry(0x433, "STM32F401xD/xE", 0x1FFF7A22, 0x1FFF7A10, 96, "STM32F4xx"),
    StmChipEntry(0x431, "STM32F411xC/xE", 0x1FFF7A22, 0x1FFF7A10, 128, "STM32F4xx"),
    StmChipEntry(0x441, "STM32F412", 0x1FFF7A22, 0x1FFF7A10, 256, "STM32F4xx"),
    StmChipEntry(0x421, "STM32F446", 0x1FFF7A22, 0x1FFF7A10, 128, "STM32F4xx"),
    # STM32F3
    StmChipEntry(0x422, "STM32F302/303xB/xC", 0x1FFFF7CC, 0x1FFFF7AC, 40, "STM32F3xx"),
    StmChipEntry(0x438, "STM32F303x6/x8 / F334", 0x1FFFF7CC, 0x1FFFF7AC, 12, "STM32F3xx"),
    StmChipEntry(0x446, "STM32F303xD/xE", 0x1FFFF7CC, 0x1FFFF7AC, 64, "STM32F3xx"),
    # STM32G0 / G4 / L4 / F7 / H7
    StmChipEntry(0x460, "STM32G07x / G08x", 0x1FFF75E0, 0x1FFF7590, 36, "STM32G0xx"),
    StmChipEntry(0x466, "STM32G03x / G04x", 0x1FFF75E0, 0x1FFF7590, 8, "STM32G0xx"),
    StmChipEntry(0x467, "STM32G0Bx / G0Cx", 0x1FFF75E0, 0x1FFF7590, 144, "STM32G0xx"),
    StmChipEntry(0x468, "STM32G431 / G441", 0x1FFF75E0, 0x1FFF7590, 32, "STM32G4xx"),
    StmChipEntry(0x469, "STM32G47x / G48x", 0x1FFF75E0, 0x1FFF7590, 128, "STM32G4xx"),
    StmChipEntry(0x415, "STM32L47x / L48x", 0x1FFF75E0, 0x1FFF7590, 96, "STM32L4xx"),
    StmChipEntry(0x435, "STM32L43x / L44x", 0x1FFF75E0, 0x1FFF7590, 64, "STM32L4xx"),
    StmChipEntry(0x449, "STM32F74x / F75x", 0x1FF0F442, 0x1FF0F420, 320, "STM32F7xx"),
    StmChipEntry(0x451, "STM32F76x / F77x", 0x1FF0F442, 0x1FF0F420, 512, "STM32F7xx"),
    StmChipEntry(0x450, "STM32H743 / H753 / H750", 0x1FF1E880, 0x1FF1E800, 512, "STM32H7x"),
    StmChipEntry(0x480, "STM32H7A3 / H7B3 / H7B0", 0x1FF1E880, 0x1FF1E800, 512, "STM32H7x"),
    StmChipEntry(0x483, "STM32H723 / H733 / H725", 0x1FF1E880, 0x1FF1E800, 320, "STM32H7x"),
)


def make_transfer_req_byte(is_ap: bool, is_read: bool, addr: int) -> int:
    value = 0x01 if is_ap else 0x00
    if is_read:
        value |= 0x02
    value |= addr & 0x0C
    return value


def decode_arm_cpu_core(cpuid: int) -> str:
    part = (cpuid >> 4) & 0x0FFF
    variant = (cpuid >> 20) & 0x0F
    revision = cpuid & 0x0F
    names = {
        0xC20: "ARM Cortex-M0",
        0xC60: "ARM Cortex-M0+",
        0xC21: "ARM Cortex-M1",
        0xC23: "ARM Cortex-M3",
        0xC24: "ARM Cortex-M4",
        0xC27: "ARM Cortex-M7",
        0xD20: "ARM Cortex-M23",
        0xD21: "ARM Cortex-M33",
        0xD22: "ARM Cortex-M55",
    }
    return f"{names.get(part, 'ARM Cortex-M')} (r{variant}p{revision})"


class SwdClient:
    """Synchronous CMSIS-DAP client (safe to use from one worker at a time)."""

    def __init__(self) -> None:
        self._sock: socket.socket | None = None
        self._cached_csw = 0
        self._clock_hz: int = 1_000_000
        self._exchange_lock = threading.RLock()
        self.last_error: str = ""

    @property
    def is_open(self) -> bool:
        return self._sock is not None

    @property
    def negotiated_clock_hz(self) -> int:
        return self._clock_hz

    def connect_tcp(self, ip: str, port: int = 3240, timeout: float = 2.0) -> None:
        self.close_tcp()
        try:
            sock = socket.create_connection((ip, port), timeout=timeout)
        except socket.timeout as exc:
            raise SwdError(
                "连接 DAP 端口超时（请确认设备在线，且 Keil 未占用调试通道）"
            ) from exc
        except OSError as exc:
            reason = getattr(exc, "strerror", None) or str(exc)
            raise SwdError(
                f"DAP 端口连接被拒绝（可能 Keil 正在调试中）：{reason}"
            ) from exc
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(6.0)
            self._sock = sock
            self._cached_csw = 0
        except OSError as exc:
            sock.close()
            raise SwdError(f"配置 DAP 套接字失败：{exc}") from exc

    def close_tcp(self) -> None:
        sock = self._sock
        self._sock = None
        self._cached_csw = 0
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def dap_exchange(self, request: bytes) -> bytes | None:
        if self._sock is None:
            return None
        if len(request) > 0xFFFF:
            return None
        with self._exchange_lock:
            sock = self._sock
            if sock is None:
                return None
            try:
                sock.sendall(
                    bytes(
                        (
                            WLE_DAP_FRAME_SYNC0,
                            WLE_DAP_FRAME_SYNC1,
                            len(request) & 0xFF,
                            (len(request) >> 8) & 0xFF,
                        )
                    )
                    + request
                )
                header = recv_exact(sock, 4)
                if (
                    not header
                    or header[0] != WLE_DAP_FRAME_SYNC0
                    or header[1] != WLE_DAP_FRAME_SYNC1
                ):
                    return None
                length = struct.unpack_from("<H", header, 2)[0]
                if length > 4096:
                    return None
                response = recv_exact(sock, length) if length else b""
                return response
            except (OSError, ValueError):
                return None

    def _clear_sticky(self) -> None:
        self.dap_exchange(bytes((0x08, 0x00, 0x1E, 0x00, 0x00, 0x00)))

    def dp_read(self, reg_addr: int) -> int | None:
        request = bytes((0x05, 0x00, 0x01, make_transfer_req_byte(False, True, reg_addr)))
        response = self.dap_exchange(request)
        if not response or len(response) < 7 or response[1] != 1 or response[2] != 1:
            return None
        return struct.unpack_from("<I", response, 3)[0]

    def dp_write(self, reg_addr: int, value: int) -> bool:
        request = bytes(
            (0x05, 0x00, 0x01, make_transfer_req_byte(False, False, reg_addr))
        ) + struct.pack("<I", value & 0xFFFFFFFF)
        response = self.dap_exchange(request)
        return bool(response and len(response) >= 3 and response[1] == 1 and response[2] == 1)

    def ap_read(self, reg_addr: int) -> int | None:
        request = bytes((0x05, 0x00, 0x01, make_transfer_req_byte(True, True, reg_addr)))
        response = self.dap_exchange(request)
        if not response or len(response) < 7 or response[1] != 1 or response[2] != 1:
            return None
        return struct.unpack_from("<I", response, 3)[0]

    def ap_write(self, reg_addr: int, value: int) -> bool:
        request = bytes(
            (0x05, 0x00, 0x01, make_transfer_req_byte(True, False, reg_addr))
        ) + struct.pack("<I", value & 0xFFFFFFFF)
        response = self.dap_exchange(request)
        return bool(response and len(response) >= 3 and response[1] == 1 and response[2] == 1)

    def _init_swd_at_clock(self, clock_hz: int) -> int | None:
        # 1. DAP_Connect (SWD)
        response = self.dap_exchange(bytes((0x02, 0x01)))
        if not response or len(response) < 2 or response[1] != 0x01:
            return None

        # 2. DAP_SWJ_Clock
        self.dap_exchange(struct.pack("<BI", 0x11, clock_hz & 0xFFFFFFFF))

        # 3. DAP_TransferConfigure: idle=4, waitRetry=200, matchRetry=200
        self.dap_exchange(bytes((0x04, 0x04, 200, 0x00, 200, 0x00)))

        # 4. DAP_SWD_Configure: 1-cycle turnaround, no data phase
        self.dap_exchange(bytes((0x13, 0x00)))

        # 5. Standard JTAG-to-SWD switch sequence: 136 bits
        if self.dap_exchange(_SWJ_JTAG_TO_SWD_SEQ) is None:
            return None

        # 6. DPIDR must be readable immediately after the line reset.
        dpidr = self.dp_read(DP_IDCODE)
        if dpidr in (None, 0, 0xFFFFFFFF):
            return None

        # 7. Clear sticky errors via the firmware's custom 6-byte WriteABORT frame.
        self._clear_sticky()

        # 8. Select AP 0 bank 0, then request Debug + System power-up.
        self.dp_write(DP_SELECT, 0x00000000)
        self.dp_write(DP_CTRLSTAT, 0x50000000)
        for _ in range(20):
            status = self.dp_read(DP_CTRLSTAT)
            if status is not None and (status & 0xA0000000) == 0xA0000000:
                break
            time.sleep(0.005)

        # 9. 32-bit, auto-increment single MEM-AP transfers.
        self._cached_csw = 0x23000052
        if not self.ap_write(AP_CSW, self._cached_csw):
            return None
        return dpidr

    def init_swd_and_ap(self, clock_hz: int = SWD_CLOCK_AUTO) -> int:
        if clock_hz <= 0:
            for candidate in SWD_AUTO_CLOCK_LADDER:
                dpidr = self._init_swd_at_clock(candidate)
                if dpidr is not None:
                    self._clock_hz = candidate
                    return dpidr
                time.sleep(0.01)
            raise SwdError(
                "未检测到目标芯片 SWD 响应（已自动尝试 1MHz → 50kHz；请检查 SWDIO / SWCLK / 就近 GND / 供电接线）"
            )

        dpidr = self._init_swd_at_clock(clock_hz)
        if dpidr is None:
            raise SwdError(
                f"未检测到目标芯片 SWD 响应（当前 {clock_hz // 1000} kHz；建议降低 SWD 时钟或使用自动降频，并检查就近 GND）"
            )
        self._clock_hz = clock_hz
        return dpidr

    def resync_swd(self) -> bool:
        if self.dap_exchange(_SWJ_JTAG_TO_SWD_SEQ) is None:
            return False
        dpidr = self.dp_read(DP_IDCODE)
        if dpidr in (None, 0, 0xFFFFFFFF):
            return False
        self._clear_sticky()
        self.dp_write(DP_SELECT, 0x00000000)
        self.dp_write(DP_CTRLSTAT, 0x50000000)
        self._cached_csw = 0x23000052
        return self.ap_write(AP_CSW, self._cached_csw)

    def disconnect_swd(self) -> None:
        if self._sock is None:
            return
        self.dap_exchange(bytes((0x03,)))

    def read_mem32(self, addr: int) -> int | None:
        request = (
            bytes((0x05, 0x00, 0x02, make_transfer_req_byte(True, False, AP_TAR)))
            + struct.pack("<I", addr & 0xFFFFFFFF)
            + bytes((make_transfer_req_byte(True, True, AP_DRW),))
        )
        for attempt in range(3):
            response = self.dap_exchange(request)
            if (
                response is not None
                and len(response) >= 7
                and response[1] == 2
                and response[2] == 1
            ):
                return struct.unpack_from("<I", response, 3)[0]
            if attempt == 0:
                self._clear_sticky()
            elif attempt == 1:
                self.resync_swd()
        return None

    def write_mem32(self, addr: int, value: int) -> bool:
        request = (
            bytes((0x05, 0x00, 0x02, make_transfer_req_byte(True, False, AP_TAR)))
            + struct.pack("<I", addr & 0xFFFFFFFF)
            + bytes((make_transfer_req_byte(True, False, AP_DRW),))
            + struct.pack("<I", value & 0xFFFFFFFF)
        )
        for attempt in range(3):
            response = self.dap_exchange(request)
            if (
                response is not None
                and len(response) >= 3
                and response[1] == 2
                and response[2] == 1
            ):
                return True
            if attempt == 0:
                self._clear_sticky()
            elif attempt == 1:
                self.resync_swd()
        return False

    def write_mem_block32(self, addr: int, words: Sequence[int]) -> bool:
        done = 0
        total = len(words)
        while done < total:
            current = (addr + done * 4) & 0xFFFFFFFF
            bytes_to_boundary = 0x400 - (current & 0x3FF)
            max_words = bytes_to_boundary // 4
            chunk = min(total - done, max_words, 240)
            if chunk <= 0:
                return False
            request = struct.pack(
                "<BBHB",
                0x06,
                0x00,
                chunk,
                make_transfer_req_byte(True, False, AP_DRW),
            ) + struct.pack(f"<{chunk}I", *(words[done : done + chunk]))
            ok = False
            for attempt in range(3):
                if self.ap_write(AP_TAR, current):
                    response = self.dap_exchange(request)
                    if response and len(response) >= 4:
                        transferred = struct.unpack_from("<H", response, 1)[0]
                        if transferred == chunk and response[3] == 0x01:
                            ok = True
                            break
                if attempt == 0:
                    self._clear_sticky()
                elif attempt == 1:
                    self.resync_swd()
            if not ok:
                return False
            done += chunk
        return True

    @staticmethod
    def _describe_transfer_status(status: int) -> str:
        mapping = {
            0x01: "OK",
            0x02: "WAIT(目标忙)",
            0x04: "FAULT(总线故障)",
            0x08: "ERROR(奇偶校验/协议错)",
            0x10: "MISMATCH",
        }
        return mapping.get(status, f"ACK=0x{status:02X}")

    def _step_down_clock(self) -> int | None:
        for candidate in SWD_AUTO_CLOCK_LADDER:
            if candidate < self._clock_hz:
                self.dap_exchange(struct.pack("<BI", 0x11, candidate & 0xFFFFFFFF))
                self._clock_hz = candidate
                return candidate
        return None

    def read_mem_block32(
        self, addr: int, word_count: int, *, max_chunk_words: int = 240
    ) -> list[int] | None:
        done = 0
        output: list[int] = []
        chunk_cap = max(1, min(240, int(max_chunk_words)))
        while done < word_count:
            current = (addr + done * 4) & 0xFFFFFFFF
            bytes_to_boundary = 0x400 - (current & 0x3FF)
            max_words = bytes_to_boundary // 4
            try_chunk = min(word_count - done, max_words, chunk_cap)
            if try_chunk <= 0:
                self.last_error = f"无效回读块长度 @ 0x{current:08X}"
                return None

            chunk_words: list[int] | None = None
            last_reason = "未知错误"
            actual_chunk = try_chunk
            for attempt in range(4):
                if attempt == 1:
                    self._clear_sticky()
                    actual_chunk = min(actual_chunk, 64)
                    chunk_cap = min(chunk_cap, 64)
                elif attempt == 2:
                    self._step_down_clock()
                    self.resync_swd()
                    actual_chunk = min(actual_chunk, 32)
                    chunk_cap = min(chunk_cap, 32)
                elif attempt == 3:
                    self._step_down_clock()
                    self.resync_swd()
                    actual_chunk = min(actual_chunk, 16)
                    chunk_cap = min(chunk_cap, 16)

                request = struct.pack(
                    "<BBHB",
                    0x06,
                    0x00,
                    actual_chunk,
                    make_transfer_req_byte(True, True, AP_DRW),
                )
                if not self.ap_write(AP_TAR, current):
                    last_reason = "写入 AP_TAR 失败（TCP 断开或 SWD 失步）"
                    continue
                response = self.dap_exchange(request)
                if response is None:
                    last_reason = "TCP 响应超时或连接断开"
                    continue
                if len(response) < 4:
                    last_reason = f"响应过短 ({len(response)}B)"
                    continue
                transferred = struct.unpack_from("<H", response, 1)[0]
                status = response[3]
                if (
                    transferred == actual_chunk
                    and status == 0x01
                    and len(response) >= 4 + actual_chunk * 4
                ):
                    chunk_words = list(
                        struct.unpack_from(f"<{actual_chunk}I", response, 4)
                    )
                    self.last_error = ""
                    break
                last_reason = (
                    f"传输不完整 ({transferred}/{actual_chunk} 字, "
                    f"{self._describe_transfer_status(status)})"
                )
            if chunk_words is None:
                self.last_error = (
                    f"{last_reason}，当前 SWD 时钟 {self._clock_hz // 1000} kHz"
                )
                return None
            output.extend(chunk_words)
            done += actual_chunk
        return output

    def write_bytes(self, addr: int, data: bytes) -> bool:
        if not data:
            return True
        aligned_start = addr & ~3
        aligned_end = (addr + len(data) + 3) & ~3
        word_count = (aligned_end - aligned_start) // 4
        words = [0xFFFFFFFF] * word_count
        if aligned_start != addr:
            head = self.read_mem32(aligned_start)
            if head is None:
                return False
            words[0] = head
        if aligned_end != addr + len(data):
            tail = self.read_mem32(aligned_end - 4)
            if tail is None:
                return False
            words[-1] = tail
        packed = bytearray(struct.pack(f"<{word_count}I", *words))
        offset = addr - aligned_start
        packed[offset : offset + len(data)] = data
        final_words = list(struct.unpack(f"<{word_count}I", packed))
        return self.write_mem_block32(aligned_start, final_words)

    def read_bytes(
        self, addr: int, length: int, *, max_chunk_words: int = 240
    ) -> bytes | None:
        if length <= 0:
            return b""
        aligned_start = addr & ~3
        aligned_end = (addr + length + 3) & ~3
        word_count = (aligned_end - aligned_start) // 4
        words = self.read_mem_block32(
            aligned_start, word_count, max_chunk_words=max_chunk_words
        )
        if words is None:
            return None
        packed = struct.pack(f"<{word_count}I", *words)
        offset = addr - aligned_start
        return packed[offset : offset + length]

    def halt_core(self) -> bool:
        for _ in range(20):
            if not self.write_mem32(DCB_DHCSR, 0xA05F0003):
                # A sticky fault is not a reason to give up immediately.
                time.sleep(0.005)
                continue
            dhcsr = self.read_mem32(DCB_DHCSR)
            if dhcsr is not None and (dhcsr & (1 << 17)):
                return True
            time.sleep(0.005)
        return False

    def write_core_reg(self, reg_index: int, value: int) -> bool:
        if not self.write_mem32(DCB_DCRDR, value):
            return False
        if not self.write_mem32(DCB_DCRSR, (1 << 16) | (reg_index & 0x1F)):
            return False
        for _ in range(30):
            dhcsr = self.read_mem32(DCB_DHCSR)
            if dhcsr is not None and (dhcsr & (1 << 16)):
                return True
        return False

    def read_core_reg(self, reg_index: int) -> int | None:
        if not self.write_mem32(DCB_DCRSR, reg_index & 0x1F):
            return None
        for _ in range(30):
            dhcsr = self.read_mem32(DCB_DHCSR)
            if dhcsr is not None and (dhcsr & (1 << 16)):
                return self.read_mem32(DCB_DCRDR)
        return None

    def step_or_run_core(self, wait_halt: bool = True, timeout_ms: int = 3000) -> bool:
        # Clear C_HALT while keeping C_DEBUGEN so the CPU runs to the BKPT #0 stub.
        if not self.write_mem32(DCB_DHCSR, 0xA05F0001):
            raise SwdError("启动目标内核运行失败")
        if not wait_halt:
            return True
        started = time.monotonic()
        while True:
            dhcsr = self.read_mem32(DCB_DHCSR)
            if dhcsr is not None:
                if dhcsr & (1 << 17):  # S_HALT: BKPT #0 reached
                    return True
                if dhcsr & (1 << 19):  # S_LOCKUP
                    self.halt_core()
                    raise SwdError("目标芯片算法执行触发 HardFault / Lockup")
            if (time.monotonic() - started) * 1000.0 > timeout_ms:
                self.halt_core()
                raise SwdError("等待目标 Flash 算法完成超时")
            time.sleep(0.002)

    def reset_and_halt(self) -> bool:
        """2-wire CoreSight VC_CORERESET + SYSRESETREQ (no NRST wire required)."""
        self.halt_core()
        self.write_mem32(DCB_DHCSR, 0xA05F0003)
        self.write_mem32(DCB_DEMCR, 0x00000001)
        # Transient bus fault during the reset pulse is expected.
        self.write_mem32(SCB_AIRCR, 0x05FA0004)
        time.sleep(0.04)
        self.resync_swd()
        for _ in range(25):
            dhcsr = self.read_mem32(DCB_DHCSR)
            if dhcsr is not None and (dhcsr & (1 << 17)):
                self.write_mem32(DCB_DEMCR, 0x00000000)
                return True
            time.sleep(0.01)
        self.write_mem32(DCB_DEMCR, 0x00000000)
        return self.halt_core()

    def sys_reset_and_run(self) -> bool:
        ok = self.write_mem32(DCB_DEMCR, 0x00000000)
        ok = self.write_mem32(DCB_DHCSR, 0xA05F0000) and ok
        ok = self.write_mem32(SCB_AIRCR, 0x05FA0004) and ok
        return ok

    def inspect_target_chip(self, clock_hz: int = SWD_CLOCK_AUTO) -> TargetChipInfo:
        info = TargetChipInfo()
        try:
            info.dpidr = self.init_swd_and_ap(clock_hz)
        except SwdError as exc:
            info.status_msg = str(exc)
            return info

        info.swd_clock_hz = self._clock_hz
        info.detected = True
        cpuid = self.read_mem32(SCB_CPUID)
        if cpuid:
            info.cpuid = cpuid
            info.core_name = decode_arm_cpu_core(cpuid)
        else:
            info.core_name = "SWD DP 已连接（无法读取 CPUID，芯片可能处于读保护）"

        for location in (0xE0042000, 0x40015800, 0x5C001000, 0xE0044000):
            value = self.read_mem32(location)
            if value is not None and (value & 0x0FFF) != 0 and value != 0xFFFFFFFF:
                info.dbgmcu_idcode = value
                info.dev_id = value & 0x0FFF
                info.rev_id = (value >> 16) & 0xFFFF
                break

        matched = next(
            (
                entry
                for entry in STM_CHIP_TABLE
                if info.dev_id != 0 and entry.dev_id == info.dev_id
            ),
            None,
        )
        if matched is not None:
            info.chip_family = matched.name
            info.sram_kb = matched.sram_kb
            info.flm_hint = matched.flm_hint

            flash_word = self.read_mem32(matched.flash_size_reg & ~3)
            if flash_word is not None:
                flash_kb = (
                    (flash_word >> 16) & 0xFFFF
                    if matched.flash_size_reg & 2
                    else flash_word & 0xFFFF
                )
                if 0 < flash_kb < 8192:
                    info.flash_kb = flash_kb
                    if info.dev_id == 0x410:
                        info.chip_family = (
                            "STM32F103C8/R8 (64KB Flash)"
                            if flash_kb <= 64
                            else "STM32F103CB/RB/VB (128KB Flash)"
                        )

            uid_words = [
                self.read_mem32(matched.uid_reg),
                self.read_mem32(matched.uid_reg + 4),
                self.read_mem32(matched.uid_reg + 8),
            ]
            if all(value is not None for value in uid_words):
                uid0, uid1, uid2 = (int(value) for value in uid_words)  # type: ignore[arg-type]
                info.uid_str = f"{uid2:08X}-{uid1:08X}-{uid0:08X}"
        elif info.dev_id != 0:
            info.chip_family = (
                f"通用 Cortex-M 芯片 (DEV_ID=0x{info.dev_id:03X}, REV=0x{info.rev_id:04X})"
            )
        else:
            info.chip_family = f"通用 ARM SWD 目标 (DPIDR=0x{info.dpidr:08X})"

        info.status_msg = "成功识别目标芯片"
        return info
