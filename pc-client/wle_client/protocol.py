"""Wire protocol shared with the ESP32-S3 firmware and the 32-bit Keil bridge.

Keep every packed structure byte-for-byte equivalent to ``protocol/wle_protocol.h``.
The firmware frames every logical message explicitly, so all multi-byte fields are
little-endian.
"""

from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass

WLE_PROTO_VERSION = 1

WLE_DISCOVER_UDP_PORT = 32400
WLE_DAP_TCP_PORT = 3240
WLE_UART_TCP_PORT = 3241
WLE_LOCAL_TCP_SERIAL_PORT = 3242

WLE_MAGIC_DISCOVER_REQ = 0x51524C57
WLE_MAGIC_DISCOVER_RESP = 0x53524C57
WLE_MAGIC_CTRL = 0x43454C57
WLE_MAGIC_SHM = 0x53454C57

WLE_DAP_FRAME_SYNC0 = 0x57
WLE_DAP_FRAME_SYNC1 = 0x4C

WLE_UART_FRAME_AUTH_REQ = 0x01
WLE_UART_FRAME_AUTH_RESP = 0x02
WLE_UART_FRAME_DATA = 0x10
WLE_UART_FRAME_CONFIG = 0x11
WLE_UART_FRAME_PING = 0x20
WLE_UART_FRAME_PONG = 0x21
WLE_UART_FRAME_TARGET_RST = 0x30

MAX_FRAME_PAYLOAD = 2048

DISCOVER_REQ_STRUCT = struct.Struct("<IB3xI")
DISCOVER_RESP_STRUCT = struct.Struct("<IBBbBIHHI32s18s16s32s")
AUTH_REQ_STRUCT = struct.Struct("<IB3x32s")
AUTH_RESP_STRUCT = struct.Struct("<IBbHII32s32s")
UART_CONFIG_STRUCT = struct.Struct("<IBBBB")
PONG_STATS_STRUCT = struct.Struct("<bBHQQQ")


class ProtocolError(ValueError):
    """Raised when a datagram or frame is malformed."""


def decode_c_string(raw: bytes) -> str:
    """Decode a fixed-size, NUL-terminated UTF-8 field tolerantly."""
    return raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()


def encode_c_string(text: str, length: int) -> bytes:
    raw = text.encode("utf-8", errors="replace")[: max(0, length - 1)]
    return raw.ljust(length, b"\x00")


@dataclass(slots=True)
class DeviceInfo:
    device_name: str = "ESP-WLE-Debug"
    ip: str = ""
    mac: str = ""
    fw_version: str = ""
    owner_host: str = ""
    dap_port: int = WLE_DAP_TCP_PORT
    uart_port: int = WLE_UART_TCP_PORT
    uart_baud: int = 115200
    rssi: int = 0
    busy: bool = False
    latency_ms: float = 0.0

    def display_label(self) -> str:
        return f"{self.device_name}  ·  {self.ip}"


def build_scan_request(nonce: int | None = None) -> tuple[bytes, int]:
    if nonce is None:
        nonce = int(time.monotonic() * 1000) & 0xFFFFFFFF
    payload = DISCOVER_REQ_STRUCT.pack(
        WLE_MAGIC_DISCOVER_REQ, WLE_PROTO_VERSION, nonce
    )
    return payload, nonce


def parse_discovery_response(
    data: bytes, source_ip: str, latency_ms: float, expected_nonce: int | None = None
) -> DeviceInfo | None:
    if len(data) < DISCOVER_RESP_STRUCT.size:
        return None
    (
        magic,
        proto_ver,
        busy,
        rssi,
        _led_mode,
        nonce,
        dap_port,
        uart_port,
        uart_baud,
        name_raw,
        mac_raw,
        fw_raw,
        owner_raw,
    ) = DISCOVER_RESP_STRUCT.unpack_from(data)
    if magic != WLE_MAGIC_DISCOVER_RESP:
        return None
    if expected_nonce is not None and nonce != expected_nonce:
        return None
    device_name = decode_c_string(name_raw) or "ESP-WLE-Debug"
    return DeviceInfo(
        device_name=device_name,
        ip=source_ip,
        mac=decode_c_string(mac_raw),
        fw_version=decode_c_string(fw_raw),
        owner_host=decode_c_string(owner_raw),
        dap_port=dap_port or WLE_DAP_TCP_PORT,
        uart_port=uart_port or WLE_UART_TCP_PORT,
        uart_baud=uart_baud or 115200,
        rssi=int(rssi),
        busy=bool(busy),
        latency_ms=round(latency_ms, 2),
        # Protocol revision is intentionally tolerated for forward compatibility.
    )


def pack_mux_frame(frame_type: int, payload: bytes = b"") -> bytes:
    if len(payload) > 0xFFFF:
        raise ProtocolError("UART 多路复用帧过长")
    return struct.pack("<BH", frame_type, len(payload)) + payload


def build_auth_request(hostname: str) -> bytes:
    payload = AUTH_REQ_STRUCT.pack(
        WLE_MAGIC_CTRL,
        WLE_PROTO_VERSION,
        encode_c_string(hostname, 32),
    )
    return pack_mux_frame(WLE_UART_FRAME_AUTH_REQ, payload)


def parse_auth_response(payload: bytes) -> dict[str, object] | None:
    if len(payload) != AUTH_RESP_STRUCT.size:
        return None
    (
        magic,
        accepted,
        rssi,
        _reserved,
        session_token,
        current_baud,
        device_name,
        reject_reason,
    ) = AUTH_RESP_STRUCT.unpack(payload)
    if magic != WLE_MAGIC_CTRL:
        return None
    return {
        "accepted": bool(accepted),
        "rssi": int(rssi),
        "session_token": int(session_token),
        "current_baud": int(current_baud),
        "device_name": decode_c_string(device_name),
        "reject_reason": decode_c_string(reject_reason),
    }


def pack_uart_config(
    baudrate: int, data_bits: int = 8, parity: int = 0, stop_bits: int = 1
) -> bytes:
    if not (1200 <= baudrate <= 5_000_000):
        raise ProtocolError("波特率超出支持范围")
    if data_bits not in (5, 6, 7, 8):
        raise ProtocolError("数据位必须是 5~8")
    if parity not in (0, 1, 2):
        raise ProtocolError("校验位参数无效")
    if stop_bits not in (1, 2):
        raise ProtocolError("停止位必须是 1 或 2")
    return UART_CONFIG_STRUCT.pack(baudrate, data_bits, parity, stop_bits, 0)


def parse_pong(payload: bytes) -> dict[str, int] | None:
    if len(payload) < PONG_STATS_STRUCT.size:
        return None
    rssi, dap_connected, _reserved, uart_rx, uart_tx, dap_cmd = (
        PONG_STATS_STRUCT.unpack_from(payload)
    )
    return {
        "rssi": int(rssi),
        "dap_connected": int(dap_connected),
        "uart_rx_total": int(uart_rx),
        "uart_tx_total": int(uart_tx),
        "dap_cmd_count": int(dap_cmd),
    }


def recv_exact(sock: socket.socket, length: int) -> bytes | None:
    """Read exactly ``length`` bytes or return None when the peer closes."""
    chunks: list[bytes] = []
    remaining = length
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def parse_hex_input(text: str) -> bytes:
    """Parse bytes entered as ``AA 55 01``, ``0xAA,0x55`` or ``AA5501``."""
    cleaned = text.replace(",", " ").replace(";", " ").replace("\n", " ").replace("\t", " ")
    tokens = [token for token in cleaned.split(" ") if token]
    if not tokens:
        return b""
    normalized: list[str] = []
    for token in tokens:
        if token.lower().startswith("0x"):
            token = token[2:]
        if not token:
            raise ProtocolError("存在空的十六进制数")
        try:
            int(token, 16)
        except ValueError as exc:
            raise ProtocolError(f"无效的十六进制输入: {token}") from exc
        if len(token) == 1:
            token = "0" + token
        if len(token) % 2:
            raise ProtocolError("每个十六进制字节必须包含两位数字（例如 0A）")
        normalized.append(token)
    hex_string = "".join(normalized)
    try:
        return bytes.fromhex(hex_string)
    except ValueError as exc:
        raise ProtocolError("无效的十六进制输入") from exc


def human_bytes(value: int) -> str:
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value / (1024 * 1024):.2f} MB"
