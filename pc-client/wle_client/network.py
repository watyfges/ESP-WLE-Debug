"""LAN discovery, exclusive wireless session, UART pass-through and local bridges."""

from __future__ import annotations

import select
import socket
import struct
import threading
import time
from dataclasses import replace
from typing import Iterable

from .protocol import (
    AUTH_RESP_STRUCT,
    MAX_FRAME_PAYLOAD,
    WLE_DISCOVER_UDP_PORT,
    WLE_LOCAL_TCP_SERIAL_PORT,
    WLE_UART_FRAME_AUTH_RESP,
    WLE_UART_FRAME_CONFIG,
    WLE_UART_FRAME_DATA,
    WLE_UART_FRAME_PING,
    WLE_UART_FRAME_PONG,
    WLE_UART_FRAME_TARGET_RST,
    WLE_UART_TCP_PORT,
    DeviceInfo,
    ProtocolError,
    build_auth_request,
    build_scan_request,
    pack_mux_frame,
    pack_uart_config,
    parse_auth_response,
    parse_discovery_response,
    parse_pong,
    recv_exact,
)
from .shared_state import WLE_SHM_NAME, KeilTelemetry, SharedStateMemory

try:  # psutil is optional at runtime; loopback and global broadcast still work.
    import psutil  # type: ignore
except Exception:  # pragma: no cover - only relevant on stripped-down installs
    psutil = None  # type: ignore[assignment]

try:
    import serial  # type: ignore
except Exception:  # pragma: no cover - COM bridge reports a clear message instead
    serial = None  # type: ignore[assignment]


class NetworkError(RuntimeError):
    """A user-presentable wireless session / serial bridge error."""


class NetworkBusyError(NetworkError):
    """The ESP-WLE server is already exclusively owned by another computer."""


def _broadcast_targets() -> set[str]:
    targets = {"255.255.255.255", "127.0.0.1", "192.168.4.1"}
    if psutil is None:
        return targets
    try:
        interfaces = psutil.net_if_addrs()
    except Exception:
        return targets
    for entries in interfaces.values():
        for entry in entries:
            if entry.family != socket.AF_INET or not entry.address or not entry.netmask:
                continue
            if entry.address.startswith("169.254.") or entry.address == "0.0.0.0":
                continue
            try:
                ip_value = struct.unpack("!I", socket.inet_aton(entry.address))[0]
                mask_value = struct.unpack("!I", socket.inet_aton(entry.netmask))[0]
                if mask_value in (0, 0xFFFFFFFF):
                    continue
                broadcast = (ip_value & mask_value) | (~mask_value & 0xFFFFFFFF)
                targets.add(socket.inet_ntoa(struct.pack("!I", broadcast)))
            except OSError:
                continue
    return targets


def scan_lan_devices(
    timeout_ms: int = 650, targets: Iterable[str] | None = None
) -> list[DeviceInfo]:
    """Broadcast a WLE discovery request and gather all responses before deadline."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("0.0.0.0", 0))
        sock.setblocking(False)
        request, nonce = build_scan_request()
        started = time.monotonic()
        for target in targets if targets is not None else _broadcast_targets():
            try:
                sock.sendto(request, (target, WLE_DISCOVER_UDP_PORT))
            except OSError:
                # A missing route for one NIC must not prevent discovery on others.
                continue

        deadline = started + max(0.05, timeout_ms / 1000.0)
        results: list[DeviceInfo] = []
        seen: set[tuple[str, str]] = set()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                readable, _, _ = select.select([sock], [], [], min(remaining, 0.2))
            except (OSError, ValueError):
                break
            if not readable:
                continue
            while True:
                try:
                    data, address = sock.recvfrom(512)
                except (BlockingIOError, OSError):
                    break
                latency_ms = (time.monotonic() - started) * 1000.0
                device = parse_discovery_response(
                    data, address[0], latency_ms, expected_nonce=nonce
                )
                if device is None:
                    continue
                key = (device.ip, device.mac)
                if key in seen:
                    continue
                seen.add(key)
                results.append(device)
        results.sort(key=lambda item: (item.busy, -item.rssi, item.device_name.casefold()))
        return results
    finally:
        sock.close()


def list_system_com_ports() -> list[str]:
    """Return the Windows SERIALCOMM mapping (for example COM3, COM12)."""
    try:
        import winreg
    except ImportError:  # pragma: no cover
        return []
    ports: list[str] = []
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM"
        ) as key:
            index = 0
            while True:
                try:
                    _name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                if isinstance(value, str) and value:
                    ports.append(value)
    except OSError:
        pass
    return sorted(set(ports), key=lambda value: (len(value), value))


class NetworkSession:
    """Thread-safe owner of the active wireless UART session and its local bridges."""

    def __init__(
        self, *, use_shared_memory: bool = True, shm_name: str = WLE_SHM_NAME
    ) -> None:
        self._life_lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._shm_lock = threading.RLock()

        self._connected_event = threading.Event()
        self._uart_sock: socket.socket | None = None
        self._uart_stop: threading.Event | None = None
        self._uart_thread: threading.Thread | None = None
        self._generation = 0
        self._active_device: DeviceInfo | None = None
        self._live_rssi = 0
        self._remote_dap_active = False
        self._rx_queue = bytearray()
        self._rx_total = 0
        self._tx_total = 0

        self._local_lock = threading.RLock()
        self._local_listener: socket.socket | None = None
        self._local_client: socket.socket | None = None
        self._local_thread: threading.Thread | None = None
        self._local_stop: threading.Event | None = None

        self._com_lock = threading.RLock()
        self._com_serial = None
        self._com_name = ""
        self._com_thread: threading.Thread | None = None
        self._com_stop: threading.Event | None = None
        self._com_error = ""

        self._shm: SharedStateMemory | None = None
        self._shm_session_owned = False
        self._swd_clock_cap_hz = 1_000_000
        self.shm_error = ""
        if use_shared_memory:
            try:
                self._shm = SharedStateMemory(shm_name)
            except OSError as exc:
                self.shm_error = str(exc)

    # ------------------------------------------------------------------ state
    @property
    def connected(self) -> bool:
        return self._connected_event.is_set()

    @property
    def current_device(self) -> DeviceInfo | None:
        with self._state_lock:
            return replace(self._active_device) if self._active_device else None

    @property
    def live_rssi(self) -> int:
        with self._state_lock:
            return self._live_rssi

    @property
    def remote_dap_active(self) -> bool:
        with self._state_lock:
            return self._remote_dap_active

    @property
    def rx_total(self) -> int:
        with self._state_lock:
            return self._rx_total

    @property
    def tx_total(self) -> int:
        with self._state_lock:
            return self._tx_total

    # ------------------------------------------------------------ LAN session
    def discover(self, timeout_ms: int = 650) -> list[DeviceInfo]:
        return scan_lan_devices(timeout_ms)

    def connect_device(self, device: DeviceInfo, timeout: float = 2.5) -> DeviceInfo:
        """Connect to the UART/control port and acquire the server's exclusive lock."""
        if not device.ip:
            raise NetworkError("设备 IP 地址为空")
        if device.uart_port <= 0 or device.uart_port > 65535:
            raise NetworkError("设备的 UART 端口无效")

        self.disconnect_device()
        sock: socket.socket | None = None
        try:
            try:
                sock = socket.create_connection(
                    (device.ip, device.uart_port or WLE_UART_TCP_PORT), timeout=timeout
                )
            except socket.timeout as exc:
                raise NetworkError(
                    f"连接超时，请确认设备在线且与电脑处于同一局域网 ({device.ip})"
                ) from exc
            except OSError as exc:
                reason = getattr(exc, "strerror", None) or str(exc)
                raise NetworkError(
                    f"无法连接 {device.ip}:{device.uart_port or WLE_UART_TCP_PORT}（{reason}）"
                ) from exc

            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(3.0)
            sock.sendall(build_auth_request(socket.gethostname()))
            header = recv_exact(sock, 3)
            if not header or header[0] != WLE_UART_FRAME_AUTH_RESP:
                raise NetworkError("服务器握手响应格式错误")
            payload_length = struct.unpack_from("<H", header, 1)[0]
            if payload_length != AUTH_RESP_STRUCT.size:
                raise NetworkError("服务器握手响应长度错误")
            payload = recv_exact(sock, payload_length)
            if payload is None:
                raise NetworkError("服务器在握手过程中断开连接")
            response = parse_auth_response(payload)
            if response is None:
                raise NetworkError("服务器握手响应校验失败")
            if not response["accepted"]:
                reason = str(response["reject_reason"] or "已被其他客户端占用")
                raise NetworkBusyError(f"连接被拒绝：{reason}")

            active = replace(device)
            if response["device_name"]:
                active.device_name = str(response["device_name"])
            if response["current_baud"]:
                active.uart_baud = int(response["current_baud"])
            active.busy = True

            stop_event = threading.Event()
            with self._life_lock:
                self._generation += 1
                generation = self._generation
                self._uart_sock = sock
                self._uart_stop = stop_event
                self._active_device = active
                self._connected_event.set()
                with self._state_lock:
                    self._live_rssi = int(response["rssi"])
                    self._remote_dap_active = False

            self._publish_shm(active, int(response["session_token"]))
            thread = threading.Thread(
                target=self._uart_worker,
                args=(sock, stop_event, generation),
                name="wle-uart-rx",
                daemon=True,
            )
            self._uart_thread = thread
            thread.start()
            sock = None  # ownership transferred to the worker / life state
            return replace(active)
        except NetworkError:
            raise
        except OSError as exc:
            raise NetworkError(f"独占会话握手失败：{exc}") from exc
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def disconnect_device(self) -> None:
        """Close the current session. Safe to call repeatedly."""
        with self._life_lock:
            self._generation += 1
            sock = self._uart_sock
            self._uart_sock = None
            stop_event = self._uart_stop
            self._uart_stop = None
            thread = self._uart_thread
            self._uart_thread = None
            self._connected_event.clear()
            if stop_event is not None:
                stop_event.set()
            with self._state_lock:
                self._active_device = None
                self._remote_dap_active = False
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._clear_shm()

    def shutdown(self) -> None:
        self.stop_com_bridge()
        self.stop_local_tcp_server()
        self.disconnect_device()
        with self._shm_lock:
            if self._shm is not None:
                self._shm.close()
                self._shm = None

    # --------------------------------------------------------------- RX worker
    def _uart_worker(
        self, sock: socket.socket, stop_event: threading.Event, generation: int
    ) -> None:
        buffer = bytearray()
        last_ping = time.monotonic()
        connection_ok = True
        try:
            while not stop_event.is_set():
                with self._life_lock:
                    if generation != self._generation or self._uart_sock is not sock:
                        break
                try:
                    readable, _, _ = select.select([sock], [], [], 0.05)
                except (OSError, ValueError):
                    break
                if readable:
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        # A spurious timeout after select() is harmless; a real
                        # EOF returns b"" immediately.
                        chunk = None
                    except OSError:
                        break
                    if chunk is not None:
                        if chunk == b"":
                            connection_ok = False
                            break
                        buffer.extend(chunk)
                        while len(buffer) >= 3:
                            frame_type, payload_length = struct.unpack_from(
                                "<BH", buffer, 0
                            )
                            if payload_length > MAX_FRAME_PAYLOAD:
                                connection_ok = False
                                break
                            if len(buffer) < 3 + payload_length:
                                break
                            payload = bytes(buffer[3 : 3 + payload_length])
                            del buffer[: 3 + payload_length]
                            self._handle_frame(frame_type, payload)
                        if not connection_ok:
                            break
                now = time.monotonic()
                if now - last_ping >= 2.5:
                    last_ping = now
                    if not self._send_mux(
                        WLE_UART_FRAME_PING, b"", generation=generation
                    ):
                        connection_ok = False
                        break
                # Consumer heartbeat: lets the gateway notice dead PCs.
                with self._life_lock:
                    still_current = (
                        generation == self._generation and self._uart_sock is sock
                    )
                if not still_current:
                    break
                if now - last_ping < 0.05:
                    # Avoid a tight loop only when the peer closes without data.
                    pass
        finally:
            self._on_uart_closed(sock, generation, unexpected=connection_ok)

    def _on_uart_closed(
        self, sock: socket.socket, generation: int, *, unexpected: bool
    ) -> None:
        with self._life_lock:
            if generation != self._generation or self._uart_sock is not sock:
                return
            self._uart_sock = None
            self._connected_event.clear()
            self._generation += 1
            with self._state_lock:
                self._remote_dap_active = False
        try:
            sock.close()
        except OSError:
            pass
        self._clear_shm()
        # ``_active_device`` is retained until the UI acknowledges the drop.
        _ = unexpected

    def _handle_frame(self, frame_type: int, payload: bytes) -> None:
        if frame_type == WLE_UART_FRAME_DATA and payload:
            with self._state_lock:
                self._rx_total += len(payload)
                self._rx_queue.extend(payload)
                if len(self._rx_queue) > 262144:
                    del self._rx_queue[:65536]
            self._forward_to_local(payload)
            self._forward_to_com(payload)
        elif frame_type == WLE_UART_FRAME_PONG:
            stats = parse_pong(payload)
            if stats is not None:
                with self._state_lock:
                    self._live_rssi = stats["rssi"]
                    self._remote_dap_active = bool(stats["dap_connected"])

    def _send_mux(
        self, frame_type: int, payload: bytes = b"", *, generation: int | None = None
    ) -> bool:
        with self._send_lock:
            with self._life_lock:
                sock = self._uart_sock
                if sock is None:
                    return False
                if generation is not None and generation != self._generation:
                    return False
            try:
                sock.sendall(pack_mux_frame(frame_type, payload))
                return True
            except OSError:
                return False

    # -------------------------------------------------------------- UART APIs
    def drain_serial(self) -> bytes:
        with self._state_lock:
            data = bytes(self._rx_queue)
            self._rx_queue.clear()
        return data

    def apply_serial_config(
        self, baudrate: int, data_bits: int = 8, parity: int = 0, stop_bits: int = 1
    ) -> bool:
        if not self.connected:
            return False
        try:
            payload = pack_uart_config(baudrate, data_bits, parity, stop_bits)
        except ProtocolError:
            return False
        return self._send_mux(WLE_UART_FRAME_CONFIG, payload)

    def send_serial_bytes(self, data: bytes) -> bool:
        if not data or not self.connected:
            return False
        position = 0
        while position < len(data):
            chunk = data[position : position + 1024]
            if not self._send_mux(WLE_UART_FRAME_DATA, chunk):
                return False
            with self._state_lock:
                self._tx_total += len(chunk)
            position += len(chunk)
        return True

    def trigger_target_reset(self) -> bool:
        if not self.connected:
            return False
        return self._send_mux(WLE_UART_FRAME_TARGET_RST, b"")

    def reset_serial_counters(self) -> None:
        with self._state_lock:
            self._rx_total = 0
            self._tx_total = 0

    # -------------------------------------------- zero-driver local TCP bridge
    @property
    def local_tcp_running(self) -> bool:
        thread = self._local_thread
        return bool(thread and thread.is_alive())

    def start_local_tcp_server(self, port: int = WLE_LOCAL_TCP_SERIAL_PORT) -> None:
        if self.local_tcp_running:
            return
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", port))
            listener.listen(1)
            listener.settimeout(0.2)
        except OSError as exc:
            listener.close()
            raise NetworkError(f"无法监听 127.0.0.1:{port}（端口可能已被占用）") from exc
        stop_event = threading.Event()
        thread = threading.Thread(
            target=self._local_tcp_worker,
            args=(listener, stop_event),
            name="wle-local-tcp",
            daemon=True,
        )
        with self._local_lock:
            self._local_listener = listener
            self._local_stop = stop_event
            self._local_thread = thread
        thread.start()

    def stop_local_tcp_server(self) -> None:
        with self._local_lock:
            stop_event = self._local_stop
            listener = self._local_listener
            client = self._local_client
            thread = self._local_thread
            self._local_stop = None
            self._local_listener = None
            self._local_client = None
            self._local_thread = None
        if stop_event is not None:
            stop_event.set()
        for sock in (listener, client):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def _local_tcp_worker(
        self, listener: socket.socket, stop_event: threading.Event
    ) -> None:
        try:
            while not stop_event.is_set():
                try:
                    client, _address = listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                client.settimeout(0.3)
                with self._local_lock:
                    previous = self._local_client
                    self._local_client = client
                if previous is not None and previous is not client:
                    try:
                        previous.close()
                    except OSError:
                        pass
                try:
                    while not stop_event.is_set():
                        try:
                            data = client.recv(1024)
                        except socket.timeout:
                            continue
                        except OSError:
                            break
                        if not data:
                            break
                        if not self.send_serial_bytes(data):
                            break
                finally:
                    with self._local_lock:
                        if self._local_client is client:
                            self._local_client = None
                    try:
                        client.close()
                    except OSError:
                        pass
        finally:
            try:
                listener.close()
            except OSError:
                pass

    def _forward_to_local(self, payload: bytes) -> None:
        with self._local_lock:
            client = self._local_client
        if client is None:
            return
        try:
            client.sendall(payload)
        except OSError:
            with self._local_lock:
                if self._local_client is client:
                    self._local_client = None
            try:
                client.close()
            except OSError:
                pass

    # ------------------------------------------------- optional virtual COM bridge
    @property
    def com_bridge_running(self) -> bool:
        thread = self._com_thread
        return bool(thread and thread.is_alive())

    @property
    def active_com_port(self) -> str:
        with self._com_lock:
            return self._com_name

    def start_com_bridge(self, com_name: str) -> None:
        self.stop_com_bridge()
        if serial is None:
            raise NetworkError("缺少 pyserial 依赖，无法使用虚拟 COM 桥接")
        if not com_name:
            raise NetworkError("请选择一个 COM 端口")
        device = self.current_device
        baudrate = device.uart_baud if device is not None else 115200
        port = None
        try:
            try:
                port = serial.Serial(
                    port=com_name,
                    baudrate=baudrate,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    timeout=0.02,
                    write_timeout=0.2,
                    exclusive=True,
                )
            except TypeError:
                port = serial.Serial(
                    port=com_name,
                    baudrate=baudrate,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    timeout=0.02,
                    write_timeout=0.2,
                )
        except Exception as exc:
            raise NetworkError(
                f"无法打开 {com_name}（可能已被其他程序占用或不存在）：{exc}"
            ) from exc

        stop_event = threading.Event()
        thread = threading.Thread(
            target=self._com_worker,
            args=(port, stop_event),
            name="wle-com-bridge",
            daemon=True,
        )
        with self._com_lock:
            self._com_serial = port
            self._com_name = com_name
            self._com_stop = stop_event
            self._com_thread = thread
            self._com_error = ""
        thread.start()

    def stop_com_bridge(self) -> None:
        with self._com_lock:
            stop_event = self._com_stop
            port = self._com_serial
            thread = self._com_thread
            self._com_stop = None
            self._com_serial = None
            self._com_name = ""
            self._com_thread = None
        if stop_event is not None:
            stop_event.set()
        if port is not None:
            try:
                port.close()
            except Exception:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def _com_worker(self, port, stop_event: threading.Event) -> None:
        try:
            while not stop_event.is_set():
                try:
                    waiting = int(getattr(port, "in_waiting", 0) or 0)
                    data = port.read(min(512, waiting) if waiting > 0 else 1)
                except Exception as exc:
                    with self._com_lock:
                        self._com_error = str(exc)
                    break
                if data and not self.send_serial_bytes(bytes(data)):
                    break
        finally:
            try:
                port.close()
            except Exception:
                pass

    def _forward_to_com(self, payload: bytes) -> None:
        with self._com_lock:
            port = self._com_serial
        if port is None:
            return
        try:
            port.write(payload)
        except Exception as exc:
            with self._com_lock:
                self._com_error = str(exc)

    # ------------------------------------------------------------- shared memory
    def set_swd_clock_cap_hz(self, hz: int) -> None:
        self._swd_clock_cap_hz = max(0, int(hz))
        with self._shm_lock:
            if self._shm is not None and self._shm_session_owned:
                self._shm.set_swd_clock_cap_hz(self._swd_clock_cap_hz)

    def _publish_shm(self, device: DeviceInfo, token: int) -> None:
        with self._shm_lock:
            if self._shm is not None:
                self._shm.publish_session(
                    device.ip,
                    device.dap_port,
                    device.device_name,
                    token,
                    swd_clock_cap_hz=self._swd_clock_cap_hz,
                )
                self._shm_session_owned = True

    def _clear_shm(self) -> None:
        with self._shm_lock:
            if self._shm is not None and self._shm_session_owned:
                try:
                    self._shm.clear_session()
                except Exception:
                    pass
                self._shm_session_owned = False

    def read_keil_telemetry(self) -> KeilTelemetry | None:
        with self._shm_lock:
            if self._shm is None:
                return None
            try:
                return self._shm.read_telemetry()
            except Exception:
                return None

    def read_shared_client_connected(self) -> bool:
        telemetry = self.read_keil_telemetry()
        return bool(telemetry and telemetry.client_connected)
