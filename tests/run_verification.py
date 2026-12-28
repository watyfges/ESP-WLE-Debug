#!/usr/bin/env python3
"""Master verification for the Python ESP-WLE Windows client.

Stages:
  1. Run the Python unit / virtual-hardware / GUI integration suite.
  2. Execute the packaged single-file exe with --smoke-test and validate its JSON report.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "dist" / "ESP-WLE-Client.exe"
TEST_FILE = ROOT / "tests" / "test_python_client.py"


def run_pytest() -> None:
    print("=== [Stage 1] Python unit, FLM, Keil sandbox, virtual-hardware and GUI tests ===")
    subprocess.run(
        [sys.executable, "-m", "pytest", str(TEST_FILE), "-q"],
        cwd=str(ROOT),
        check=True,
    )


def run_packaged_smoke() -> None:
    print("\n=== [Stage 2] Packaged single-file exe smoke test ===")
    if not EXE.is_file():
        raise FileNotFoundError(f"Missing packaged client: {EXE}. Run scripts/build_all.ps1 first.")
    with tempfile.TemporaryDirectory(prefix="wle_smoke_") as temp_dir:
        report_path = Path(temp_dir) / "smoke.json"
        completed = subprocess.run(
            [str(EXE), "--smoke-test", str(report_path)],
            cwd=str(ROOT),
            timeout=120,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"Packaged exe smoke test exited with {completed.returncode}")
        if not report_path.is_file():
            raise RuntimeError("Packaged exe did not produce a smoke report")
        report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report.get("ok") is True, report
    assert report.get("pages") == 6, report
    assert int(report.get("driver_bytes", 0)) > 1024, report
    assert report.get("version"), report
    print(
        f"[PASS] {EXE.name}: {EXE.stat().st_size / (1024 * 1024):.1f} MB, "
        f"{report['pages']} pages, Keil driver {report['driver_bytes']} bytes, version {report['version']}"
    )


if __name__ == "__main__":
    run_pytest()
    run_packaged_smoke()
    print("\nALL VERIFICATION STAGES PASSED")
