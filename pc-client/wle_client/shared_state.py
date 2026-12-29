"""Cross-bitness shared-memory bridge used by the Keil AGDI / CMSIS-DAP driver."""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

from .protocol import WLE_MAGIC_SHM

WLE_SHM_NAME = "Local\\ESP_WLE_Debug_SharedState_v1"
FILE_MAP_ALL_ACCESS = 0xF001F
PAGE_READWRITE = 0x04
ERROR_ALREADY_EXISTS = 183


class WleSharedState(ctypes.Structure):
    """Byte-identical to ``wle_shared_state_t`` (200 bytes, pack(1))."""

    _pack_ = 1
    _fields_ = [
        ("magic", ctypes.c_uint32),
        ("struct_size", ctypes.c_uint32),
        ("client_connected", ctypes.c_uint32),
        ("target_ipv4_host_order", ctypes.c_uint32),
        ("target_ip_str", ctypes.c_char * 24),
        ("dap_port", ctypes.c_uint16),
        ("swd_clock_cap_khz", ctypes.c_uint16),
        ("session_token", ctypes.c_uint32),
        ("device_name", ctypes.c_char * 32),
        ("keil_pid", ctypes.c_uint32),
        ("keil_session_active", ctypes.c_uint32),
        ("keil_stage", ctypes.c_uint32),
        ("keil_swj_clock_hz", ctypes.c_uint32),
        ("keil_target_dpidr", ctypes.c_uint32),
        ("keil_block_write_cnt", ctypes.c_uint32),
        ("keil_tx_bytes", ctypes.c_uint64),
        ("keil_rx_bytes", ctypes.c_uint64),
        ("keil_session_bytes", ctypes.c_uint64),
        ("keil_last_update_ms", ctypes.c_uint64),
        ("keil_status_text", ctypes.c_char * 64),
    ]


SHARED_STATE_SIZE = ctypes.sizeof(WleSharedState)


@dataclass(slots=True)
class KeilTelemetry:
    client_connected: bool = False
    device_name: str = ""
    target_ip: str = ""
    dap_port: int = 3240
    swd_clock_cap_khz: int = 0
    keil_pid: int = 0
    session_active: bool = False
    stage: int = 0
    swj_clock_hz: int = 0
    target_dpidr: int = 0
    block_write_cnt: int = 0
    tx_bytes: int = 0
    rx_bytes: int = 0
    session_bytes: int = 0
    last_update_ms: int = 0
    status_text: str = ""


def _kernel32():
    if sys.platform != "win32":
        raise OSError("ESP-WLE 的 Keil 共享内存仅支持 Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileMappingW.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPCWSTR,
    ]
    kernel.CreateFileMappingW.restype = wintypes.HANDLE
    kernel.MapViewOfFile.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_size_t,
    ]
    kernel.MapViewOfFile.restype = ctypes.c_void_p
    kernel.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    kernel.UnmapViewOfFile.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetTickCount64.argtypes = []
    kernel.GetTickCount64.restype = ctypes.c_uint64
    return kernel


def tick_count64() -> int:
    """Milliseconds since boot, matching GetTickCount64() in the Keil driver."""
    if sys.platform == "win32":
        try:
            return int(_kernel32().GetTickCount64())
        except Exception:
            pass
    return int(time.monotonic() * 1000)


class SharedStateMemory:
    """Owns a mapping of the fixed-size ``Local\\ESP_WLE_Debug_SharedState_v1``."""

    def __init__(self, name: str = WLE_SHM_NAME) -> None:
        self._kernel = _kernel32()
        self._handle: int | None = None
        self._address: int | None = None
        self._state: WleSharedState | None = None

        handle = self._kernel.CreateFileMappingW(
            wintypes.HANDLE(-1),
            None,
            PAGE_READWRITE,
            0,
            SHARED_STATE_SIZE,
            name,
        )
        if not handle:
            error = ctypes.get_last_error()
            raise OSError(error, f"无法创建共享内存映射 (WinError {error})")
        self._handle = int(handle)
        existed = ctypes.get_last_error() == ERROR_ALREADY_EXISTS

        address = self._kernel.MapViewOfFile(
            handle, FILE_MAP_ALL_ACCESS, 0, 0, SHARED_STATE_SIZE
        )
        if not address:
            error = ctypes.get_last_error()
            self._kernel.CloseHandle(handle)
            self._handle = None
            raise OSError(error, f"无法映射共享内存 (WinError {error})")
        self._address = int(address)
        self._state = WleSharedState.from_address(self._address)

        if (not existed) or self._state.magic != WLE_MAGIC_SHM:
            ctypes.memset(self._address, 0, SHARED_STATE_SIZE)
            self._state.magic = WLE_MAGIC_SHM
            self._state.struct_size = SHARED_STATE_SIZE
            self._state.dap_port = 3240
        elif self._state.struct_size != SHARED_STATE_SIZE:
            # Every revision starts with magic/size; repair if the layout drifted.
            self._state.magic = WLE_MAGIC_SHM
            self._state.struct_size = SHARED_STATE_SIZE

    @property
    def state(self) -> WleSharedState:
        if self._state is None:
            raise RuntimeError("共享内存已关闭")
        return self._state

    def publish_session(
        self,
        ip: str,
        dap_port: int,
        device_name: str,
        session_token: int,
        swd_clock_cap_hz: int | None = None,
    ) -> None:
        state = self.state
        state.magic = WLE_MAGIC_SHM
        state.struct_size = SHARED_STATE_SIZE
        state.target_ip_str = ip.encode("utf-8", errors="replace")[:23]
        state.dap_port = int(dap_port)
        if swd_clock_cap_hz is not None:
            state.swd_clock_cap_khz = max(0, min(65535, int(swd_clock_cap_hz) // 1000))
        state.device_name = device_name.encode("utf-8", errors="replace")[:31]
        state.session_token = int(session_token) & 0xFFFFFFFF
        state.client_connected = 1

    def set_swd_clock_cap_hz(self, hz: int) -> None:
        if self._state is None:
            return
        self._state.swd_clock_cap_khz = max(0, min(65535, int(hz) // 1000))

    def clear_session(self) -> None:
        if self._state is None:
            return
        self._state.client_connected = 0
        self._state.target_ip_str = b""

    def read_telemetry(self) -> KeilTelemetry | None:
        if self._state is None:
            return None
        state = self._state
        return KeilTelemetry(
            client_connected=bool(state.client_connected),
            device_name=bytes(state.device_name).split(b"\x00", 1)[0].decode(
                "utf-8", errors="replace"
            ),
            target_ip=bytes(state.target_ip_str).split(b"\x00", 1)[0].decode(
                "utf-8", errors="replace"
            ),
            dap_port=int(state.dap_port),
            swd_clock_cap_khz=int(state.swd_clock_cap_khz),
            keil_pid=int(state.keil_pid),
            session_active=bool(state.keil_session_active),
            stage=int(state.keil_stage),
            swj_clock_hz=int(state.keil_swj_clock_hz),
            target_dpidr=int(state.keil_target_dpidr),
            block_write_cnt=int(state.keil_block_write_cnt),
            tx_bytes=int(state.keil_tx_bytes),
            rx_bytes=int(state.keil_rx_bytes),
            session_bytes=int(state.keil_session_bytes),
            last_update_ms=int(state.keil_last_update_ms),
            status_text=bytes(state.keil_status_text).split(b"\x00", 1)[0].decode(
                "utf-8", errors="replace"
            ),
        )

    def close(self) -> None:
        if self._state is not None:
            # Session owners clear this explicitly through NetworkSession
            # (disconnect/shutdown). Read-only diagnostics that merely opened
            # the mapping must not clear the live session flag on exit.
            self._state = None
        if self._address:
            self._kernel.UnmapViewOfFile(self._address)
            self._address = None
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
