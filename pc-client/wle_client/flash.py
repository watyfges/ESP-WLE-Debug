"""Wireless SWD flash workflow: built-in STM32F1 engine + Keil FLM runner."""

from __future__ import annotations

import struct
import threading
import time

from .firmware import (
    FirmwareError,
    FirmwareImage,
    ParsedFlmAlgorithm,
    load_firmware_file,
    parse_keil_flm_file,
)
from .swd import SwdClient, SwdError, TargetChipInfo

FLASH_KEYR = 0x40022004
FLASH_SR = 0x4002200C
FLASH_CR = 0x40022010
FLASH_AR = 0x40022014
RCC_CR = 0x40021000
DBGMCU_CR = 0xE0042004

STM32F1_DEV_IDS = {0x410, 0x412, 0x414, 0x430, 0x418, 0x420, 0x428}

STM32F1_PROG_STUB = (
    0x2A00,  # cmp r2, #0
    0xD007,  # beq done
    0x8804,  # ldrh r4, [r0, #0]
    0x800C,  # strh r4, [r1, #0]
    0x681C,  # busy: ldr r4, [r3, #0]
    0x07E4,  # lsls r4, r4, #31 (test BSY)
    0xD4FC,  # bmi busy
    0x3002,  # adds r0, #2
    0x3102,  # adds r1, #2
    0x3A01,  # subs r2, #1
    0xE7F4,  # b loop
    0x2000,  # done: movs r0, #0
    0xBE00,  # bkpt #0
    0xBF00,  # nop padding
)


class FlashError(RuntimeError):
    """A user-presentable flashing failure."""


class FlashJob:
    """Cross-thread progress/log state polled by the Qt page."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.running = False
        self.finished = False
        self.success = False
        self.progress = 0.0
        self.speed_kbps = 0.0
        self.stage_text = "就绪"
        self.logs: list[str] = []

    def begin(self) -> None:
        with self._lock:
            self.running = True
            self.finished = False
            self.success = False
            self.progress = 0.0
            self.speed_kbps = 0.0
            self.stage_text = "正在准备烧录..."
            self.logs = []

    def add_log(self, message: str) -> None:
        with self._lock:
            self.logs.append(message)
            if len(self.logs) > 500:
                del self.logs[:100]

    def set_stage(self, text: str, progress: float) -> None:
        with self._lock:
            self.stage_text = text
            self.progress = max(0.0, min(1.0, float(progress)))

    def set_speed(self, kbps: float) -> None:
        with self._lock:
            self.speed_kbps = max(0.0, float(kbps))

    def finish(self, success: bool) -> None:
        with self._lock:
            self.success = success
            self.running = False
            self.finished = True
            if success:
                self.progress = 1.0

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "running": self.running,
                "finished": self.finished,
                "success": self.success,
                "progress": self.progress,
                "speed_kbps": self.speed_kbps,
                "stage_text": self.stage_text,
                "logs": tuple(self.logs),
            }


def compute_covered_sectors(
    flm: ParsedFlmAlgorithm, image: FirmwareImage
) -> list[int]:
    """Expand the FLM sector table into exact sector start addresses that overlap firmware."""
    all_sectors: list[tuple[int, int]] = []
    for index, sector_range in enumerate(flm.sector_ranges):
        current = sector_range.start_offset
        end_offset = (
            flm.sector_ranges[index + 1].start_offset
            if index + 1 < len(flm.sector_ranges)
            else flm.dev_size
        )
        while current < end_offset and sector_range.sector_size > 0:
            all_sectors.append(
                ((flm.dev_addr + current) & 0xFFFFFFFF, sector_range.sector_size)
            )
            current += sector_range.sector_size

    needed: set[int] = set()
    for segment in image.segments:
        seg_start = segment.base_addr
        seg_end = seg_start + len(segment.data)
        for sec_start, sec_size in all_sectors:
            sec_end = sec_start + sec_size
            if max(seg_start, sec_start) < min(seg_end, sec_end):
                needed.add(sec_start)
    return sorted(needed)


def _call_flm_function(
    swd: SwdClient,
    fn_addr: int,
    bkpt_lr: int,
    stack_sp: int,
    static_base_r9: int,
    r0: int,
    r1: int,
    r2: int,
    r3: int,
    timeout_ms: int,
) -> int:
    if not swd.halt_core():
        raise SwdError("无法暂停目标芯片 CPU")
    wanted = {
        0: r0,
        1: r1,
        2: r2,
        3: r3,
        9: static_base_r9,
        13: stack_sp,
        14: bkpt_lr | 1,
        15: fn_addr | 1,
        16: 0x01000000,
        20: 1,  # PRIMASK=1: block pending IRQs while running Flash stub/FLM
    }
    for register, value in wanted.items():
        if not swd.write_core_reg(register, value):
            raise SwdError(f"写入内核寄存器 R{register} 失败")
    swd.step_or_run_core(True, timeout_ms)
    result = swd.read_core_reg(0)
    if result is None:
        raise SwdError("读取 Flash 算法返回值失败")
    return result


def _flash_builtin_stm32f1(
    swd: SwdClient,
    chip: TargetChipInfo,
    image: FirmwareImage,
    job: FlashJob,
) -> None:
    page_size = (
        2048
        if chip.dev_id in (0x414, 0x430, 0x418) or chip.flash_kb > 128
        else 1024
    )
    flash_base = chip.flash_base or 0x08000000
    flash_size = chip.flash_kb * 1024 if chip.flash_kb > 0 else 128 * 1024
    flash_end = flash_base + flash_size
    for segment in image.segments:
        seg_end = segment.base_addr + len(segment.data)
        if segment.base_addr < flash_base or seg_end > flash_end:
            extra = ""
            if chip.dev_id == 0x410 and chip.flash_kb == 64:
                extra = "；若芯片实际为 128KB 扩容片，请改选 Keil FLM · STM32F10x_128.FLM"
            raise FlashError(
                "固件地址范围超出目标芯片 Flash 容量 "
                f"(0x{flash_base:08X}–0x{flash_end:08X})，请检查 BIN 起始地址{extra}"
            )

    if not swd.halt_core():
        raise FlashError("无法暂停 STM32 内核")

    # Best-effort: freeze IWDG/WWDG while halted so watchdogs cannot reset mid-flash.
    dbgmcu = swd.read_mem32(DBGMCU_CR)
    if dbgmcu is not None:
        swd.write_mem32(DBGMCU_CR, dbgmcu | 0x00000300)

    # STM32F1 Flash controller requires HSI (8 MHz) to be running.
    rcc_cr = swd.read_mem32(RCC_CR)
    if rcc_cr is not None and (rcc_cr & 0x01) == 0:
        swd.write_mem32(RCC_CR, rcc_cr | 0x01)
        for _ in range(10):
            if ((swd.read_mem32(RCC_CR) or 0) & 0x02) != 0:
                break
            time.sleep(0.002)

    try:
        cr = swd.read_mem32(FLASH_CR)
        if cr is None:
            raise FlashError("无法读取 STM32 Flash 控制寄存器")
        if cr & 0x80:
            if not swd.write_mem32(FLASH_KEYR, 0x45670123):
                raise FlashError("写入 Flash 解锁序列失败")
            if not swd.write_mem32(FLASH_KEYR, 0xCDEF89AB):
                raise FlashError("写入 Flash 解锁序列失败")
        if not swd.write_mem32(FLASH_SR, 0x34):
            raise FlashError("清除 Flash 状态寄存器失败")

        def wait_busy() -> bool:
            for _ in range(500):
                status = swd.read_mem32(FLASH_SR)
                if status is None:
                    return False
                if (status & 0x01) == 0:
                    return (status & 0x14) == 0
                time.sleep(0.002)
            return False

        # 1. Erase every page touched by the firmware.
        pages: set[int] = set()
        for segment in image.segments:
            first = (segment.base_addr // page_size) * page_size
            last_addr = segment.base_addr + len(segment.data)
            end = ((last_addr + page_size - 1) // page_size) * page_size
            pages.update(range(first, end, page_size))
        ordered_pages = sorted(pages)
        for index, page_addr in enumerate(ordered_pages, start=1):
            progress = 0.08 + 0.17 * ((index - 1) / max(1, len(ordered_pages)))
            job.set_stage(
                f"内置引擎正在擦除页 0x{page_addr:08X} ({index}/{len(ordered_pages)})",
                progress,
            )
            if not swd.write_mem32(FLASH_CR, 0x02):
                raise FlashError("写入 Flash 擦除控制字失败")
            if not swd.write_mem32(FLASH_AR, page_addr):
                raise FlashError("写入 Flash 页地址失败")
            if not swd.write_mem32(FLASH_CR, 0x42):
                raise FlashError("启动 Flash 页擦除失败")
            if not wait_busy():
                raise FlashError("擦除 Flash 页失败（可能开启了读/写保护）")
        if not swd.write_mem32(FLASH_CR, 0x00):
            raise FlashError("关闭 Flash 擦除模式失败")

        # 2. Put the 28-byte Thumb halfword writer into SRAM.
        stub_addr = 0x20000000
        buffer_addr = 0x20000100
        chunk_size = 1024
        stub = struct.pack(f"<{len(STM32F1_PROG_STUB)}H", *STM32F1_PROG_STUB)
        if not swd.write_bytes(stub_addr, stub):
            raise FlashError("写入 SRAM 烧录加速固件桩失败")

        if not swd.write_mem32(FLASH_CR, 0x01):
            raise FlashError("开启 Flash 编程模式失败")
        written_total = 0
        started = time.monotonic()
        for segment in image.segments:
            position = 0
            while position < len(segment.data):
                chunk = segment.data[position : position + chunk_size]
                aligned = bytearray(chunk)
                if len(aligned) & 1:
                    aligned.append(0xFF)
                destination = segment.base_addr + position
                if not swd.write_bytes(buffer_addr, bytes(aligned)):
                    raise FlashError("传输数据块到目标 SRAM 失败")
                _call_flm_function(
                    swd,
                    stub_addr,
                    stub_addr + 24,
                    0x20001800,
                    0,
                    buffer_addr,
                    destination,
                    len(aligned) // 2,
                    FLASH_SR,
                    3000,
                )
                sr = swd.read_mem32(FLASH_SR)
                if sr is not None and (sr & 0x14):
                    swd.write_mem32(FLASH_SR, 0x34)
                    raise FlashError(
                        f"STM32 Flash 编程错误 @ 0x{destination:08X} "
                        f"(SR=0x{sr:02X}，可能写保护或页未擦除)"
                    )
                if sr is not None and (sr & 0x20):
                    swd.write_mem32(FLASH_SR, 0x20)
                written_total += len(chunk)
                position += len(chunk)
                seconds = max(0.001, time.monotonic() - started)
                kbps = (written_total / 1024.0) / seconds
                job.set_speed(kbps)
                progress = 0.25 + 0.60 * (written_total / max(1, image.total_bytes))
                job.set_stage(
                    f"正在写入 Flash 0x{destination:08X} "
                    f"({written_total} / {image.total_bytes} B · {kbps:.1f} KB/s)",
                    progress,
                )
    finally:
        # Best effort: clear PG and never leave the target flash controller unlocked.
        try:
            swd.write_mem32(FLASH_CR, 0x00)
            swd.write_mem32(FLASH_CR, 0x80)
        except Exception:
            pass


def _safe_uninit(
    swd: SwdClient,
    function_address: int,
    bkpt_addr: int,
    stack_top: int,
    static_base: int,
    mode: int,
) -> None:
    try:
        _call_flm_function(
            swd,
            function_address,
            bkpt_addr,
            stack_top,
            static_base,
            mode,
            0,
            0,
            0,
            1000,
        )
    except Exception:
        pass


def _verify_image(swd: SwdClient, image: FirmwareImage, job: FlashJob) -> None:
    verified = 0
    prev_clock = swd.negotiated_clock_hz
    for segment in image.segments:
        position = 0
        while position < len(segment.data):
            chunk = segment.data[position : position + 1024]
            address = segment.base_addr + position
            read_back = swd.read_bytes(address, len(chunk), max_chunk_words=128)
            if swd.negotiated_clock_hz != prev_clock:
                job.add_log(
                    f"[校验] 检测到回读干扰，已自动降频至 {swd.negotiated_clock_hz // 1000} kHz 并缩小分块重试"
                )
                prev_clock = swd.negotiated_clock_hz
            if read_back is None:
                detail = swd.last_error or "未知错误"
                raise FlashError(
                    f"校验回读 Flash 数据失败 @ 0x{address:08X}（{detail}）"
                )
            if read_back != chunk:
                for offset, (expected, actual) in enumerate(zip(chunk, read_back)):
                    if expected != actual:
                        raise FlashError(
                            f"校验不一致 @ 0x{address + offset:08X} "
                            f"(期望 0x{expected:02X}, 实际 0x{actual:02X})"
                        )
                raise FlashError("校验回读长度不一致")
            verified += len(chunk)
            position += len(chunk)
            progress = 0.85 + 0.12 * (verified / max(1, image.total_bytes))
            job.set_stage(
                f"正在回读校验数据 ({verified} / {image.total_bytes} B)...", progress
            )
    job.add_log("[校验] 全量字节回读比对 100% 一致！")


def _finish(job: FlashJob, success: bool, message: str) -> bool:
    job.add_log(message)
    snapshot = job.snapshot()
    job.set_stage(message, 1.0 if success else float(snapshot["progress"]))
    job.finish(success)
    return success


def execute_wireless_flash_job(
    esp_ip: str,
    dap_port: int,
    firmware_path: str,
    flm_path: str,
    bin_base_addr: int,
    verify_after: bool,
    reset_run_after: bool,
    job: FlashJob,
    clock_hz: int = 0,
    reset_before_flash: bool = True,
) -> bool:
    """Connect, identify, erase/program/verify/reset. Always finishes ``job`` safely."""
    job.begin()
    swd: SwdClient | None = None
    try:
        job.set_stage("正在解析固件文件...", 0.02)
        try:
            image = load_firmware_file(firmware_path, bin_base_addr)
        except FirmwareError as exc:
            return _finish(job, False, f"[错误] {exc}")
        job.add_log(
            f"[固件] 解析成功: {len(image.segments)} 段, 共 {image.total_bytes} 字节 "
            f"(0x{image.min_addr:08X} ~ 0x{image.max_addr:08X})"
        )

        job.set_stage("正在建立无线 SWD 连接...", 0.05)
        swd = SwdClient()
        swd.connect_tcp(esp_ip, dap_port)
        chip = swd.inspect_target_chip(clock_hz=clock_hz)
        if not chip.detected:
            raise FlashError(chip.status_msg)
        job.add_log(f"[SWD] 已建立连接，SWD 时钟 {chip.swd_clock_hz // 1000} kHz")
        job.add_log(f"[芯片] 识别到: {chip.chip_family} | 内核: {chip.core_name}")

        if reset_before_flash:
            job.set_stage("正在执行两线软复位停机...", 0.06)
            if swd.reset_and_halt():
                job.add_log(
                    "[复位] 已执行两线软复位停机 (VC_CORERESET)，已暂停目标外设与 DMA"
                )
            else:
                job.add_log(
                    "[警告] 目标未响应两线软复位停机，已回退到常规暂停内核模式"
                )
                swd.halt_core()

        if not flm_path:
            if chip.dev_id not in STM32F1_DEV_IDS:
                raise FlashError(
                    "当前芯片不是 STM32F1 系列，请选择对应的 Keil .FLM 算法文件后烧录"
                )
            job.add_log("[算法] 使用内置免依赖 STM32 SRAM 加速烧录引擎")
            _flash_builtin_stm32f1(swd, chip, image, job)
        else:
            try:
                flm = parse_keil_flm_file(flm_path)
            except FirmwareError as exc:
                raise FlashError(str(exc)) from exc
            job.add_log(
                f"[算法] 已加载 FLM: {flm.device_name} (页大小 {flm.page_size} B)"
            )
            if not swd.halt_core():
                raise FlashError("无法暂停目标芯片内核")

            sram_base = chip.sram_base
            bkpt_addr = sram_base
            algo_base = sram_base + 0x20
            algo_end = (algo_base + len(flm.ram_image) + 15) & ~15
            page_buffer_addr = algo_end
            stack_top = page_buffer_addr + flm.page_size + 0x400
            static_base = algo_base + flm.rw_static_base_offset
            if chip.sram_kb > 0:
                sram_end = sram_base + chip.sram_kb * 1024
                if stack_top + 0x100 > sram_end:
                    raise FlashError("所选 .FLM 算法与页缓冲超出目标芯片 SRAM 容量")

            job.set_stage("正在向目标 SRAM 注入 .FLM 算法...", 0.08)
            if not swd.write_mem32(bkpt_addr, 0xBE00BE00):
                raise FlashError("写入 BKPT 跳板失败")
            if not swd.write_bytes(algo_base, flm.ram_image):
                raise FlashError("向目标 SRAM 下载 .FLM 算法失败")

            init_erase = _call_flm_function(
                swd,
                algo_base + flm.fn_init,
                bkpt_addr,
                stack_top,
                static_base,
                flm.dev_addr,
                8_000_000,
                1,
                0,
                flm.timeout_prog_ms,
            )
            if init_erase != 0:
                raise FlashError(f"FLM Init(Erase) 返回失败 (r0={init_erase})")

            sectors = compute_covered_sectors(flm, image)
            if not sectors:
                raise FlashError("固件地址不在所选 .FLM Flash 地址范围内")
            for index, sector_addr in enumerate(sectors):
                progress = 0.10 + 0.15 * ((index + 1) / len(sectors))
                job.set_stage(
                    f"正在擦除扇区 0x{sector_addr:08X} ({index + 1}/{len(sectors)})...",
                    progress,
                )
                result = _call_flm_function(
                    swd,
                    algo_base + flm.fn_erase_sector,
                    bkpt_addr,
                    stack_top,
                    static_base,
                    sector_addr,
                    0,
                    0,
                    0,
                    flm.timeout_erase_ms,
                )
                if result != 0:
                    _safe_uninit(
                        swd,
                        algo_base + flm.fn_uninit,
                        bkpt_addr,
                        stack_top,
                        static_base,
                        1,
                    )
                    raise FlashError(f"擦除扇区失败 (地址 0x{sector_addr:08X})")
            _safe_uninit(
                swd,
                algo_base + flm.fn_uninit,
                bkpt_addr,
                stack_top,
                static_base,
                1,
            )

            init_program = _call_flm_function(
                swd,
                algo_base + flm.fn_init,
                bkpt_addr,
                stack_top,
                static_base,
                flm.dev_addr,
                8_000_000,
                2,
                0,
                flm.timeout_prog_ms,
            )
            if init_program != 0:
                raise FlashError(f"FLM Init(Program) 返回失败 (r0={init_program})")

            written_total = 0
            started = time.monotonic()
            page_size = flm.page_size
            for segment in image.segments:
                current = (segment.base_addr // page_size) * page_size
                segment_end = segment.base_addr + len(segment.data)
                while current < segment_end:
                    page = bytearray([flm.val_empty]) * page_size
                    overlap_start = max(current, segment.base_addr)
                    overlap_end = min(current + page_size, segment_end)
                    if overlap_end > overlap_start:
                        source_start = overlap_start - segment.base_addr
                        page[
                            overlap_start - current : overlap_end - current
                        ] = segment.data[source_start : source_start + (overlap_end - overlap_start)]
                    if not swd.write_bytes(page_buffer_addr, bytes(page)):
                        _safe_uninit(
                            swd,
                            algo_base + flm.fn_uninit,
                            bkpt_addr,
                            stack_top,
                            static_base,
                            2,
                        )
                        raise FlashError("写入页缓冲至 SRAM 失败")
                    result = _call_flm_function(
                        swd,
                        algo_base + flm.fn_program_page,
                        bkpt_addr,
                        stack_top,
                        static_base,
                        current,
                        page_size,
                        page_buffer_addr,
                        0,
                        flm.timeout_prog_ms,
                    )
                    if result != 0:
                        _safe_uninit(
                            swd,
                            algo_base + flm.fn_uninit,
                            bkpt_addr,
                            stack_top,
                            static_base,
                            2,
                        )
                        raise FlashError("FLM ProgramPage 失败")
                    if overlap_end > overlap_start:
                        written_total += overlap_end - overlap_start
                    current += page_size
                    seconds = max(0.001, time.monotonic() - started)
                    kbps = (written_total / 1024.0) / seconds
                    job.set_speed(kbps)
                    progress = 0.25 + 0.60 * min(
                        1.0, written_total / max(1, image.total_bytes)
                    )
                    job.set_stage(
                        f"正在写入 Flash 0x{overlap_start:08X} "
                        f"({written_total} / {image.total_bytes} B · {kbps:.1f} KB/s)",
                        progress,
                    )
            _safe_uninit(
                swd,
                algo_base + flm.fn_uninit,
                bkpt_addr,
                stack_top,
                static_base,
                2,
            )

        if verify_after:
            _verify_image(swd, image, job)

        if reset_run_after:
            job.set_stage("正在复位并启动目标芯片...", 0.98)
            if not swd.sys_reset_and_run():
                raise FlashError("发送 SYSRESETREQ 复位失败")
            job.add_log("[复位] 已发送 SYSRESETREQ 复位并运行用户程序")

        return _finish(job, True, "[完成] 无线烧录成功！")
    except (FlashError, SwdError, FirmwareError, ValueError) as exc:
        return _finish(job, False, f"[错误] {exc}")
    except Exception as exc:  # Defensive: never leave the UI stuck in "flashing".
        return _finish(job, False, f"[错误] 烧录过程中发生未预期异常: {exc}")
    finally:
        if swd is not None:
            try:
                swd.disconnect_swd()
            except Exception:
                pass
            try:
                swd.close_tcp()
            except Exception:
                pass
