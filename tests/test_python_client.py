"""Automated tests for the Python Windows client (offline + virtual ESP32/STM32)."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLIENT_DIR = ROOT / "pc-client"
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

# Must be set before PySide6 creates a QApplication.  QT_QPA_FONTDIR lets the
# offscreen platform see the installed Noto/SimHei fonts on Windows.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")


def _hex_record(address: int, record_type: int, payload: bytes) -> str:
    header = bytes(
        (len(payload), (address >> 8) & 0xFF, address & 0xFF, record_type)
    )
    checksum = (-(sum(header) + sum(payload))) & 0xFF
    return ":" + (header + payload + bytes((checksum,))).hex().upper()


def _make_multi_segment_hex(path: Path) -> Path:
    lines = [
        _hex_record(0, 0x04, bytes((0x08, 0x00))),
        _hex_record(
            0,
            0x00,
            bytes(
                (
                    0x00,
                    0x20,
                    0x00,
                    0x20,
                    0x09,
                    0x00,
                    0x00,
                    0x08,
                    0x11,
                    0x22,
                    0x33,
                    0x44,
                    0x55,
                    0x66,
                    0x77,
                    0x88,
                )
            ),
        ),
        _hex_record(0x0400, 0x00, bytes((0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF, 0x12, 0x34))),
        _hex_record(0, 0x01, b""),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


@pytest.fixture(scope="module")
def mock_esp32():
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "tests" / "mock_esp32_server.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=str(ROOT),
    )
    ready = ""
    try:
        ready = process.stdout.readline().strip() if process.stdout else ""
        assert "MOCK_ESP32_READY" in ready, f"Mock server failed to start: {ready}"
        time.sleep(0.15)
        yield process
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()


# --------------------------------------------------------------------------
# Protocol / firmware / FLM / Keil integration
# --------------------------------------------------------------------------
def test_protocol_packing_and_hex_input():
    from wle_client.protocol import (
        AUTH_REQ_STRUCT,
        AUTH_RESP_STRUCT,
        DISCOVER_REQ_STRUCT,
        DISCOVER_RESP_STRUCT,
        PONG_STATS_STRUCT,
        UART_CONFIG_STRUCT,
        ProtocolError,
        decode_c_string,
        encode_c_string,
        parse_hex_input,
    )

    assert DISCOVER_REQ_STRUCT.size == 12
    assert DISCOVER_RESP_STRUCT.size == 118
    assert AUTH_REQ_STRUCT.size == 40
    assert AUTH_RESP_STRUCT.size == 80
    assert UART_CONFIG_STRUCT.size == 8
    assert PONG_STATS_STRUCT.size == 28
    assert decode_c_string(encode_c_string("ESP-WLE-测试", 32)) == "ESP-WLE-测试"
    assert parse_hex_input("AA 55 01 02") == b"\xaa\x55\x01\x02"
    assert parse_hex_input("0xAA,0x55; 0x0A") == b"\xaa\x55\x0a"
    with pytest.raises(ProtocolError):
        parse_hex_input("ZZ")


def test_shared_state_layout_and_telemetry():
    from wle_client.network import NetworkSession
    from wle_client.shared_state import SHARED_STATE_SIZE, tick_count64

    assert SHARED_STATE_SIZE == 200
    # Never touch the production Local\ESP_WLE_Debug_SharedState_v1 mapping:
    # the user's live client/Keil may own it while tests run.
    session = NetworkSession(shm_name=f"Local\\ESP_WLE_Debug_Test_{os.getpid()}")
    try:
        assert session._shm is not None
        state = session._shm.state
        state.keil_pid = 4321
        state.keil_session_active = 1
        state.keil_stage = 2
        state.keil_swj_clock_hz = 4_000_000
        state.keil_target_dpidr = 0x1BA01477
        state.keil_block_write_cnt = 7
        state.keil_tx_bytes = 2048
        state.keil_rx_bytes = 1024
        state.keil_session_bytes = 1536
        state.keil_last_update_ms = tick_count64()
        state.keil_status_text = b"Keil programming"
        session._shm_session_owned = True
        session.set_swd_clock_cap_hz(100_000)
        telemetry = session.read_keil_telemetry()
        assert telemetry is not None
        assert telemetry.swd_clock_cap_khz == 100
        assert telemetry.keil_pid == 4321
        assert telemetry.session_active is True
        assert telemetry.stage == 2
        assert telemetry.target_dpidr == 0x1BA01477
        assert telemetry.tx_bytes == 2048
        assert telemetry.status_text == "Keil programming"
        # Leave a clean idle state for later GUI polling in this process.
        session._shm_session_owned = False
        state.swd_clock_cap_khz = 0
        state.keil_session_active = 0
        state.keil_last_update_ms = 0
    finally:
        session.shutdown()


def test_idle_client_does_not_clear_another_sessions_shared_target():
    """A test/second client that never connected must not wipe live target info."""
    from wle_client.network import NetworkSession
    from wle_client.shared_state import SharedStateMemory

    name = f"Local\\ESP_WLE_Debug_Test_Owner_{os.getpid()}"
    owner = SharedStateMemory(name)
    try:
        owner.publish_session("192.168.78.154", 3240, "ESP-WLE-8B7C", 0x12345678)
        idle_client = NetworkSession(shm_name=name)
        idle_client.shutdown()
        telemetry = owner.read_telemetry()
        assert telemetry is not None
        assert telemetry.target_ip == "192.168.78.154"
        assert telemetry.device_name == "ESP-WLE-8B7C"
        assert telemetry.client_connected is True
    finally:
        owner.close()


def test_firmware_hex_bin_parser(tmp_path: Path):
    from wle_client.firmware import FirmwareError, load_firmware_file

    hex_path = _make_multi_segment_hex(tmp_path / "firmware.hex")
    image = load_firmware_file(hex_path)
    assert len(image.segments) == 2
    assert image.segments[0].base_addr == 0x08000000
    assert len(image.segments[0].data) == 16
    assert image.segments[1].base_addr == 0x08000400
    assert image.segments[1].data == bytes((0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF, 0x12, 0x34))
    assert image.total_bytes == 24
    assert image.min_addr == 0x08000000
    assert image.max_addr == 0x08000408

    binary = tmp_path / "firmware.bin"
    binary.write_bytes(b"\x01\x02\x03\x04\x05")
    binary_image = load_firmware_file(binary, 0x08001000)
    assert binary_image.segments[0].base_addr == 0x08001000
    assert binary_image.total_bytes == 5

    bad_checksum = tmp_path / "bad.hex"
    bad_checksum.write_text(
        _hex_record(0, 0, b"\x11\x22")[:-2] + "00\n" + _hex_record(0, 1, b"") + "\n",
        encoding="ascii",
    )
    with pytest.raises(FirmwareError, match="校验和"):
        load_firmware_file(bad_checksum)
    empty_bin = tmp_path / "empty.bin"
    empty_bin.write_bytes(b"")
    with pytest.raises(FirmwareError, match="为空"):
        load_firmware_file(empty_bin)


def test_real_keil_flm_parser():
    from wle_client.firmware import (
        FirmwareError,
        parse_keil_flm_file,
        scan_installed_flm_files,
    )
    from wle_client.keil import auto_detect_root

    candidates = scan_installed_flm_files(auto_detect_root())
    assert candidates, "Expected Keil CMSIS-Packs/.FLM files in the development environment"
    target = next(
        (item for item in candidates if item.display_name == "STM32F10x_128.FLM"),
        candidates[0],
    )
    parsed = parse_keil_flm_file(target.full_path)
    assert parsed.valid is True
    assert parsed.page_size == 1024
    assert parsed.dev_size > 0
    assert len(parsed.ram_image) > 0
    assert parsed.fn_init and parsed.fn_erase_sector and parsed.fn_program_page
    assert parsed.sector_ranges
    if target.display_name == "STM32F10x_128.FLM":
        assert parsed.dev_addr == 0x08000000
        assert parsed.dev_size == 128 * 1024
        assert "STM32F10x" in parsed.device_name

    broken = target.full_path
    with pytest.raises(FirmwareError):
        # Parsing a path that is not an ELF/FLM must fail cleanly.
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".flm", delete=False) as handle:
            handle.write(b"not an elf")
            temp_name = handle.name
        try:
            parse_keil_flm_file(temp_name)
        finally:
            os.unlink(temp_name)
    _ = broken


def test_keil_tools_ini_add_remove_is_lossless(tmp_path: Path):
    from wle_client.keil import (
        check_status,
        install_debugger,
        remove_debugger,
        update_fallback_target,
    )
    from wle_client.resources import asset_path

    source_root = Path(r"C:\Keil_v5")
    if not (source_root / "TOOLS.INI").is_file():
        pytest.skip("Keil MDK is not installed on this machine")

    fake_root = tmp_path / "Keil_v5"
    bin_dir = fake_root / "ARM" / "BIN"
    bin_dir.mkdir(parents=True)
    shutil.copyfile(source_root / "TOOLS.INI", fake_root / "TOOLS.INI")
    for name in ("CMSIS_AGDI.dll", "CMSIS_DAP.dll"):
        shutil.copyfile(source_root / "ARM" / "BIN" / name, bin_dir / name)
    optional_v8m = source_root / "ARM" / "BIN" / "CMSIS_AGDI_V8M.dll"
    if optional_v8m.is_file():
        shutil.copyfile(optional_v8m, bin_dir / optional_v8m.name)

    # The live machine may already have ESP-WLE-Debug registered. Normalize the
    # sandbox copy to a clean baseline first so the test is repeatable after the
    # real debugger has been installed.
    remove_debugger(str(fake_root))
    original = (fake_root / "TOOLS.INI").read_bytes()
    assert b"ESP-WLE-Debug" not in original
    dll_bytes = asset_path("CMSIS_DAP.dll").read_bytes()
    assert len(dll_bytes) > 1024

    ok, message = install_debugger(str(fake_root), dll_bytes)
    assert ok, message
    status = check_status(str(fake_root))
    assert status.keil_found and status.debugger_installed
    installed_ini = (fake_root / "TOOLS.INI").read_bytes()
    assert b"ESP-WLE-Debug" in installed_ini
    assert b"ESP_WLE\\ESP_WLE_AGDI.dll" in installed_ini
    assert (fake_root / "ARM" / "ESP_WLE" / "CMSIS_DAP.dll").read_bytes() == dll_bytes
    assert (fake_root / "ARM" / "ESP_WLE" / "ESP_WLE_AGDI.dll").is_file()
    update_fallback_target(str(fake_root), "127.0.0.1", 3240, "Mock Device")
    assert (fake_root / "ARM" / "ESP_WLE" / "last_target.txt").read_text(
        encoding="utf-8"
    ).strip() == "127.0.0.1:3240:Mock Device"

    ok, message = remove_debugger(str(fake_root))
    assert ok, message
    assert (fake_root / "TOOLS.INI").read_bytes() == original
    assert not (fake_root / "ARM" / "ESP_WLE").exists()
    assert not check_status(str(fake_root)).debugger_installed


# --------------------------------------------------------------------------
# Live end-to-end against virtual ESP32-S3 + virtual STM32F103C8
# --------------------------------------------------------------------------
def test_live_discovery_session_uart_swd_flash_lock(mock_esp32, tmp_path: Path):
    from wle_client.flash import FlashJob, execute_wireless_flash_job
    from wle_client.network import (
        NetworkBusyError,
        NetworkSession,
        list_system_com_ports,
        scan_lan_devices,
    )
    from wle_client.swd import SwdClient

    # Discovery over loopback plus directed broadcasts.
    devices = scan_lan_devices(850)
    mock = next(
        (item for item in devices if item.ip == "127.0.0.1" and item.device_name == "ESP-WLE-MockS3"),
        None,
    )
    assert mock is not None, f"Mock not found in {devices}"
    assert mock.dap_port == 3240 and mock.uart_port == 3241 and mock.busy is False

    first = NetworkSession(use_shared_memory=False)
    second = NetworkSession(use_shared_memory=False)
    local_client: socket.socket | None = None
    try:
        connected = first.connect_device(mock)
        assert first.connected and connected.device_name == "ESP-WLE-MockS3"
        assert first.live_rssi == -46
        with pytest.raises(NetworkBusyError):
            second.connect_device(mock)
        assert not second.connected

        # Full-duplex UART + dynamic baud rate configuration.
        assert first.apply_serial_config(921600, 8, 0, 1)
        payload = b"HelloWirelessSTM32!"
        assert first.send_serial_bytes(payload)
        received = bytearray()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and b"MCU_ECHO:" not in received:
            received.extend(first.drain_serial())
            time.sleep(0.02)
        assert bytes(received) == b"MCU_ECHO:" + payload
        assert first.tx_total == len(payload) and first.rx_total == len(received)

        # SWD chip inspection.
        swd = SwdClient()
        swd.connect_tcp("127.0.0.1", 3240)
        info = swd.inspect_target_chip()
        assert info.detected
        assert info.dpidr == 0x1BA01477
        assert info.flash_kb == 64
        assert "Cortex-M3" in info.core_name
        assert info.uid_str == "99AABBCC-55667788-11223344"
        swd.disconnect_swd()
        swd.close_tcp()

        # Multi-segment HEX wireless flash with the built-in STM32F1 engine + full verify.
        hex_path = _make_multi_segment_hex(tmp_path / "live_fw.hex")
        job = FlashJob()
        ok = execute_wireless_flash_job(
            "127.0.0.1",
            3240,
            str(hex_path),
            "",
            0x08000000,
            True,
            True,
            job,
        )
        snapshot = job.snapshot()
        assert ok and snapshot["success"] and snapshot["finished"]
        assert snapshot["progress"] == 1.0
        assert any("100% 一致" in line for line in snapshot["logs"])  # type: ignore[union-attr]

        # Local zero-driver TCP serial server forwards both directions.
        first.start_local_tcp_server(3242)
        assert first.local_tcp_running
        local_client = socket.create_connection(("127.0.0.1", 3242), timeout=2)
        local_client.settimeout(2)
        local_client.sendall(b"LOCAL")
        local_received = bytearray()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and b"MCU_ECHO:LOCAL" not in local_received:
            try:
                local_received.extend(local_client.recv(1024))
            except socket.timeout:
                break
        assert bytes(local_received) == b"MCU_ECHO:LOCAL"
        local_client.close()
        local_client = None
        first.stop_local_tcp_server()
        assert not first.local_tcp_running

        # Disconnect releases the exclusive lock for the waiting second client.
        first.disconnect_device()
        assert not first.connected
        time.sleep(0.15)
        assert not second.connected
        second.connect_device(mock)
        assert second.connected
        second.disconnect_device()
        assert isinstance(list_system_com_ports(), list)
    finally:
        if local_client is not None:
            local_client.close()
        first.shutdown()
        second.shutdown()


def test_com_bridge_roundtrip_with_fake_serial(monkeypatch, mock_esp32):
    """Exercise the pyserial bridge threads without requiring a real COM pair."""
    import queue

    import wle_client.network as network_module

    class FakePort:
        def __init__(self) -> None:
            self.incoming: queue.Queue[bytes] = queue.Queue()
            self.written = bytearray()
            self.closed = False

        @property
        def in_waiting(self) -> int:
            return self.incoming.qsize()

        def feed(self, data: bytes) -> None:
            self.incoming.put(data)

        def read(self, _size: int) -> bytes:
            try:
                return self.incoming.get(timeout=0.02)
            except queue.Empty:
                return b""

        def write(self, data: bytes) -> int:
            self.written.extend(data)
            return len(data)

        def close(self) -> None:
            self.closed = True

    class FakeSerialModule:
        EIGHTBITS = 8
        PARITY_NONE = "N"
        STOPBITS_ONE = 1

        def __init__(self) -> None:
            self.instances: list[FakePort] = []

        def Serial(self, **_kwargs) -> FakePort:  # noqa: N802 - pyserial's public name
            port = FakePort()
            self.instances.append(port)
            return port

    fake_module = FakeSerialModule()
    monkeypatch.setattr(network_module, "serial", fake_module)
    session = network_module.NetworkSession(use_shared_memory=False)
    try:
        devices = network_module.scan_lan_devices(800)
        mock = next(item for item in devices if item.device_name == "ESP-WLE-MockS3")
        session.connect_device(mock)
        session.start_com_bridge("COM_TEST")
        assert session.com_bridge_running
        assert session.active_com_port == "COM_TEST"
        port = fake_module.instances[-1]
        port.feed(b"FROM_COM")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and b"MCU_ECHO:FROM_COM" not in port.written:
            time.sleep(0.02)
        assert b"MCU_ECHO:FROM_COM" in port.written
        session.stop_com_bridge()
        assert not session.com_bridge_running
        assert port.closed
    finally:
        session.shutdown()


# --------------------------------------------------------------------------
# GUI construction / page navigation / drawing smoke
# --------------------------------------------------------------------------
def test_gui_six_pages_render_offscreen():
    from PySide6.QtWidgets import QApplication

    from wle_client.__main__ import _apply_appearance
    from wle_client.main_window import MainWindow, PAGE_INFO

    app = QApplication.instance() or QApplication([])
    _apply_appearance(app)
    window = MainWindow(auto_scan=False, use_shared_memory=False)
    window.show()
    for _ in range(5):
        app.processEvents()
    try:
        assert window.stack.count() == len(PAGE_INFO)
        for key in PAGE_INFO:
            window.set_page(key)
            app.processEvents()
            assert window.stack.currentWidget() is window.pages[key]
            pixmap = window.grab()
            assert not pixmap.isNull()
            assert pixmap.width() == window.width()
        # Verify all 3 board wiring diagrams render cleanly.
        window.set_page("wiring")
        for board_key in ("s3", "esp01", "esp12e"):
            window.wiring_page.select_board(board_key)
            app.processEvents()
            assert window.wiring_page.diagram.board == board_key
            w_pix = window.wiring_page.diagram.grab()
            assert not w_pix.isNull()
        # Verify SWD clock change signal emits selected Hz.
        emitted_clocks: list[int] = []
        window.firmware_page.swd_clock_changed.connect(emitted_clocks.append)
        window.firmware_page.swd_clock_combo.setCurrentIndex(4)  # 100 kHz
        app.processEvents()
        assert emitted_clocks and emitted_clocks[-1] == 100_000
        window.firmware_page.swd_clock_combo.setCurrentIndex(0)
        app.processEvents()
        # Selecting a page updates the shared header and nav selection.
        window.set_page("serial")
        assert window.page_title.text() == "串口终端"
        assert window.nav_buttons["serial"].isChecked()
        assert window.connection_pill.property("connected") is False
    finally:
        window.close()
        app.processEvents()


def test_gui_live_workflow_with_mock(mock_esp32, tmp_path: Path):
    """Drive the actual window/thread-pool integration against the virtual target."""
    from PySide6.QtWidgets import QApplication

    from wle_client.__main__ import _apply_appearance
    from wle_client.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    _apply_appearance(app)
    window = MainWindow(auto_scan=False, use_shared_memory=False)
    window.show()
    app.processEvents()

    def pump_until(predicate, timeout: float = 6.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        app.processEvents()
        return bool(predicate())

    try:
        window.start_scan()
        assert pump_until(lambda: not window._scanning, 4.0)
        assert window.devices, "GUI scan did not discover the mock device"
        mock = next(
            item for item in window.devices if item.device_name == "ESP-WLE-MockS3"
        )
        window.set_page("devices")
        window._connect_device(mock)
        assert pump_until(
            lambda: window.current_device is not None and not window._connecting, 5.0
        )
        assert window.network.connected
        assert pump_until(
            lambda: window.chip_info.detected and not window._inspecting, 5.0
        )
        assert window.chip_info.flash_kb == 64
        assert window.connection_pill.property("connected") is True
        assert window.devices_page.portal_button.isEnabled() is True
        assert window.chip_page.copy_button.isEnabled()

        # Built-in engine is required by the virtual STM32 stub.
        window.set_page("firmware")
        window.firmware_page.algo_combo.setCurrentIndex(0)
        hex_path = _make_multi_segment_hex(tmp_path / "gui_fw.hex")
        window.firmware_page.load_firmware(str(hex_path))
        app.processEvents()
        assert window.firmware_page.flash_button.isEnabled()
        window.firmware_page.flash_button.click()
        assert pump_until(lambda: window._flashing, 1.0)
        assert pump_until(lambda: not window._flashing, 12.0)
        snapshot = window._flash_job.snapshot() if window._flash_job else {}
        assert snapshot.get("success") is True, snapshot
        assert window.firmware_page.progress.value() == 100

        # UART terminal path, including the GUI timer drain/render.
        window.set_page("serial")
        window.serial_page.send_edit.setText("GUI-LIVE")
        window.serial_page.send_button.click()
        assert pump_until(
            lambda: b"MCU_ECHO:GUI-LIVE" in window.serial_page._buffer, 3.0
        )
        assert "MCU_ECHO:GUI-LIVE" in window.serial_page.terminal.toPlainText()

        window.disconnect_device()
        app.processEvents()
        assert not window.network.connected
        assert window.current_device is None
        assert window.devices_page.portal_button.isEnabled() is False
        assert window.connection_pill.property("connected") is False
    finally:
        if window._flashing:
            pump_until(lambda: not window._flashing, 5.0)
        window.close()
        app.processEvents()


def test_swd_auto_clock_reset_halt_and_retry(mock_esp32):
    """Verify auto clock ladder, 2-wire VC_CORERESET+SYSRESETREQ, and retry with resync."""
    from wle_client.swd import (
        DCB_DEMCR,
        SCB_AIRCR,
        SWD_CLOCK_AUTO,
        SwdClient,
    )

    swd = SwdClient()
    swd.connect_tcp("127.0.0.1", 3240)
    try:
        # 1. Auto clock ladder negotiates a valid frequency and populates TargetChipInfo.
        info = swd.inspect_target_chip(clock_hz=SWD_CLOCK_AUTO)
        assert info.detected is True
        assert info.swd_clock_hz == 1_000_000
        assert swd.negotiated_clock_hz == 1_000_000

        # 2. reset_and_halt writes VC_CORERESET (DEMCR=1), SYSRESETREQ (AIRCR=0x05FA0004),
        #    resyncs SWD, and clears DEMCR back to 0.
        recorded_writes: list[tuple[int, int]] = []
        orig_write_mem32 = swd.write_mem32

        def spy_write_mem32(addr: int, value: int) -> bool:
            recorded_writes.append((addr, value))
            return orig_write_mem32(addr, value)

        swd.write_mem32 = spy_write_mem32  # type: ignore[method-assign]
        assert swd.reset_and_halt() is True
        swd.write_mem32 = orig_write_mem32  # type: ignore[method-assign]

        assert (DCB_DEMCR, 0x00000001) in recorded_writes
        assert (SCB_AIRCR, 0x05FA0004) in recorded_writes
        assert recorded_writes[-1] == (DCB_DEMCR, 0x00000000)

        # 3. Transient dap_exchange failures in read_mem32 & write_mem_block32 trigger
        #    resync_swd() and recover transparently.
        resync_calls = 0
        orig_resync = swd.resync_swd

        def spy_resync() -> bool:
            nonlocal resync_calls
            resync_calls += 1
            return orig_resync()

        swd.resync_swd = spy_resync  # type: ignore[method-assign]

        orig_exchange = swd.dap_exchange
        fail_countdown = {"n": 2}

        def flaky_read_exchange(req: bytes) -> bytes | None:
            if req and req[0] == 0x05 and fail_countdown["n"] > 0:
                fail_countdown["n"] -= 1
                return None
            return orig_exchange(req)

        swd.dap_exchange = flaky_read_exchange  # type: ignore[method-assign]
        cpuid = swd.read_mem32(0xE000ED00)
        assert cpuid == 0x411FC231
        assert resync_calls >= 1

        resync_calls = 0
        fail_block = {"n": 2}

        def flaky_block_exchange(req: bytes) -> bytes | None:
            if req and req[0] == 0x06 and fail_block["n"] > 0:
                fail_block["n"] -= 1
                return None
            return orig_exchange(req)

        swd.dap_exchange = flaky_block_exchange  # type: ignore[method-assign]
        assert swd.write_mem_block32(0x20000100, [0x12345678, 0x9ABCDEF0]) is True
        assert resync_calls >= 1

        # 4. read_mem_block32 shrinks chunk size, steps down SWD clock on repeated
        #    parity/protocol errors (ACK=0x08), and records exact last_error on failure.
        swd._clock_hz = 1_000_000
        seen_read_chunks: list[int] = []
        parity_fail_left = {"n": 2}

        def flaky_parity_read(req: bytes) -> bytes | None:
            if req and req[0] == 0x06 and (req[4] & 0x02):
                cnt = int.from_bytes(req[2:4], "little")
                seen_read_chunks.append(cnt)
                if parity_fail_left["n"] > 0:
                    parity_fail_left["n"] -= 1
                    return bytes((0x06, 12, 0x00, 0x08))  # partial + parity error
            return orig_exchange(req)

        swd.dap_exchange = flaky_parity_read  # type: ignore[method-assign]
        recovered = swd.read_mem_block32(0x20000100, 128, max_chunk_words=128)
        assert recovered is not None and len(recovered) == 128
        assert recovered[0] == 0x12345678 and recovered[1] == 0x9ABCDEF0
        assert seen_read_chunks[0] == 128
        assert any(c <= 32 for c in seen_read_chunks)
        assert swd.negotiated_clock_hz == 400_000
        assert swd.last_error == ""

        def always_parity_err(req: bytes) -> bytes | None:
            if req and req[0] == 0x06 and (req[4] & 0x02):
                return bytes((0x06, 3, 0x00, 0x08))
            return orig_exchange(req)

        swd.dap_exchange = always_parity_err  # type: ignore[method-assign]
        assert swd.read_mem_block32(0x20000100, 64, max_chunk_words=64) is None
        assert "奇偶校验" in swd.last_error
        assert "3/" in swd.last_error
    finally:
        swd.disconnect_swd()
        swd.close_tcp()
