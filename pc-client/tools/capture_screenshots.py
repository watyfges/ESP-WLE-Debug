"""Drive the real GUI against the virtual target and save documentation screenshots."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

CLIENT_DIR = Path(__file__).resolve().parents[1]
ROOT = CLIENT_DIR.parent
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

from PySide6.QtWidgets import QApplication  # noqa: E402

from wle_client.__main__ import _apply_appearance  # noqa: E402
from wle_client.main_window import MainWindow, PAGE_INFO  # noqa: E402


def hex_record(address: int, record_type: int, payload: bytes) -> str:
    header = bytes((len(payload), (address >> 8) & 0xFF, address & 0xFF, record_type))
    checksum = (-(sum(header) + sum(payload))) & 0xFF
    return ":" + (header + payload + bytes((checksum,))).hex().upper()


def make_demo_firmware(path: Path) -> None:
    lines = [
        hex_record(0, 0x04, bytes((0x08, 0x00))),
        hex_record(
            0,
            0,
            bytes.fromhex(
                "00200020090000081122334455667788"
                "0102030405060708090A0B0C0D0E0F10"
                "A1B2C3D4E5F60718293A4B5C6D7E8F90"
            ),
        ),
        hex_record(0x0400, 0x00, bytes.fromhex("AABBCCDDEEFF1234")),
        hex_record(0, 0x01, b""),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def main() -> int:
    output_dir = ROOT / "docs" / "screenshots"
    output_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = tempfile.TemporaryDirectory(prefix="wle_shots_")
    firmware_path = Path(temp_dir.name) / "ESP-WLE-Demo.hex"
    make_demo_firmware(firmware_path)

    mock = subprocess.Popen(
        [sys.executable, str(ROOT / "tests" / "mock_esp32_server.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert mock.stdout is not None
    ready = mock.stdout.readline().strip()
    if "MOCK_ESP32_READY" not in ready:
        raise RuntimeError(f"Mock server failed to start: {ready}")
    time.sleep(0.15)

    app = QApplication([])
    _apply_appearance(app)
    window = MainWindow(auto_scan=False, use_shared_memory=False)
    window.resize(1380, 880)
    window.show()

    def pump_until(predicate, timeout: float = 8.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        app.processEvents()
        return bool(predicate())

    def process(ms: int = 300) -> None:
        deadline = time.monotonic() + ms / 1000.0
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)

    def capture(name: str) -> None:
        process(160)
        window.toast.hide()
        path = output_dir / f"{name}.png"
        if not window.grab().save(str(path)):
            raise RuntimeError(f"Failed to save {path}")
        print(f"saved {path}")

    try:
        window.start_scan()
        assert pump_until(lambda: not window._scanning, 4.0)
        mock_device = next(
            item for item in window.devices if item.device_name == "ESP-WLE-MockS3"
        )
        window.set_page("devices")
        window._connect_device(mock_device)
        assert pump_until(
            lambda: window.current_device is not None and not window._connecting, 5.0
        )
        assert pump_until(
            lambda: window.chip_info.detected and not window._inspecting, 6.0
        )
        window._scan_flms(window.keil_page.root)
        process(400)

        window.set_page("devices")
        capture("devices")
        window.set_page("chip")
        capture("chip")

        window.set_page("firmware")
        window.firmware_page.algo_combo.setCurrentIndex(0)
        window.firmware_page.load_firmware(str(firmware_path))
        process(120)
        window.firmware_page.flash_button.click()
        assert pump_until(lambda: window._flashing, 1.0)
        assert pump_until(lambda: not window._flashing, 15.0)
        assert window._flash_job is not None and window._flash_job.success
        window.resize(1380, 1100)
        process(350)
        capture("firmware")
        window.resize(1380, 880)

        window.set_page("serial")
        window.serial_page.send_edit.setText("Hello from ESP-WLE!")
        window.serial_page.send_button.click()
        assert pump_until(
            lambda: b"MCU_ECHO:Hello from ESP-WLE!" in window.serial_page._buffer,
            3.0,
        )
        capture("serial")

        window.set_page("keil")
        window.keil_page.poll_telemetry()
        capture("keil")

        window.set_page("overview")
        process(600)
        capture("overview")
    finally:
        if window._flashing:
            pump_until(lambda: not window._flashing, 8.0)
        window.close()
        app.processEvents()
        mock.terminate()
        try:
            mock.wait(timeout=3)
        except subprocess.TimeoutExpired:
            mock.kill()
        temp_dir.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
