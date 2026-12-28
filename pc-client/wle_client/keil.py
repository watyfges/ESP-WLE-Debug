"""Lossless Keil MDK debugger registration (TOOLS.INI + ARM\\ESP_WLE)."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path


class KeilError(RuntimeError):
    """A user-presentable Keil integration error."""


@dataclass(slots=True)
class KeilInstallStatus:
    keil_root: str
    keil_found: bool = False
    debugger_installed: bool = False
    detail_msg: str = ""


def normalize_root(root: str | os.PathLike[str]) -> str:
    return str(root).strip().rstrip("\\/")


def _file_exists(path: Path) -> bool:
    return path.is_file()


def _dir_exists(path: Path) -> bool:
    return path.is_dir()


def auto_detect_root() -> str:
    """Find the Keil MDK root from its registry key, then common install folders."""
    try:
        import winreg
    except ImportError:  # pragma: no cover
        winreg = None  # type: ignore[assignment]
    if winreg is not None:
        for registry_path in (
            r"SOFTWARE\WOW6432Node\Keil\Products\MDK",
            r"SOFTWARE\Keil\Products\MDK",
        ):
            try:
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE, registry_path, 0, winreg.KEY_READ
                ) as key:
                    value, _kind = winreg.QueryValueEx(key, "Path")
            except OSError:
                continue
            if not isinstance(value, str) or not value.strip():
                continue
            arm_dir = normalize_root(value)
            candidates = [Path(arm_dir).parent, Path(arm_dir)]
            for candidate in candidates:
                if _file_exists(candidate / "TOOLS.INI"):
                    return str(candidate)

    for candidate in (
        r"C:\Keil_v5",
        r"D:\Keil_v5",
        r"E:\Keil_v5",
        r"C:\Keil",
        r"D:\Keil",
        r"C:\Program Files\Keil_v5",
    ):
        if _file_exists(Path(candidate) / "TOOLS.INI"):
            return candidate
    return r"C:\Keil_v5"


def check_status(raw_root: str) -> KeilInstallStatus:
    root = normalize_root(raw_root)
    status = KeilInstallStatus(root)
    root_path = Path(root)
    ini_path = root_path / "TOOLS.INI"
    if not _file_exists(ini_path):
        status.keil_found = False
        status.detail_msg = "未找到 TOOLS.INI，请手动指定 Keil_v5 根目录"
        return status
    status.keil_found = True
    try:
        text = ini_path.read_bytes().decode("latin-1")
    except OSError as exc:
        status.detail_msg = f"无法读取 TOOLS.INI：{exc}"
        return status
    in_ini = ("ESP-WLE-Debug" in text) or ("ESP_WLE\\" in text)
    dll_ok = _file_exists(root_path / "ARM" / "ESP_WLE" / "ESP_WLE_AGDI.dll") and _file_exists(
        root_path / "ARM" / "ESP_WLE" / "CMSIS_DAP.dll"
    )
    status.debugger_installed = bool(in_ini and dll_ok)
    if status.debugger_installed:
        status.detail_msg = "已安装 ESP-WLE-Debug（可在 Keil → Debug 中直接选择）"
    else:
        status.detail_msg = "已定位 Keil MDK，尚未添加 ESP-WLE-Debug 调试器"
    return status


def _split_text_lines(text: str) -> tuple[list[str], str, bool]:
    eol = "\r\n" if "\r\n" in text else "\n"
    trailing_newline = text.endswith("\n")
    lines = text.split("\n")
    if trailing_newline and lines:
        lines.pop()
    lines = [line[:-1] if line.endswith("\r") else line for line in lines]
    if not lines:
        lines = [""]
    return lines, eol, trailing_newline


def _clean_section_esp_wle(lines: list[str], sec_start: int, sec_end: int) -> int:
    removed_tokens: set[str] = set()
    index = sec_start + 1
    while index < sec_end:
        trimmed = lines[index].lstrip(" \t")
        if trimmed.startswith("TDRV") and (
            "ESP_WLE\\" in trimmed or "ESP-WLE-Debug" in trimmed
        ):
            equal_index = trimmed.find("=")
            if equal_index >= 0:
                removed_tokens.add(trimmed[:equal_index].rstrip(" \t"))
            del lines[index]
            sec_end -= 1
        else:
            index += 1

    if not removed_tokens:
        return sec_end
    for index in range(sec_start + 1, sec_end):
        trimmed = lines[index].lstrip(" \t")
        if not trimmed.startswith("CPUDLL"):
            continue
        left = lines[index].find("(")
        right = lines[index].find(")", left if left >= 0 else 0)
        if left < 0 or right <= left:
            continue
        inside = lines[index][left + 1 : right]
        kept = [
            item.strip(" \t")
            for item in inside.split(",")
            if item.strip(" \t") and item.strip(" \t") not in removed_tokens
        ]
        lines[index] = lines[index][: left + 1] + ",".join(kept) + lines[index][right:]
    return sec_end


def _add_section_esp_wle(
    lines: list[str], sec_start: int, sec_end: int, has_v8m_dll: bool
) -> int:
    sec_end = _clean_section_esp_wle(lines, sec_start, sec_end)
    used_numbers: set[int] = set()
    last_tdrv_line = sec_start
    for index in range(sec_start + 1, sec_end):
        trimmed = lines[index].lstrip(" \t")
        if trimmed.startswith("TDRV"):
            equal_index = trimmed.find("=")
            if equal_index > 4:
                match = re.match(r"\s*(\d+)", trimmed[4:equal_index])
                used_numbers.add(int(match.group(1)) if match else 0)
                last_tdrv_line = index

    def allocate_number() -> int:
        number = 0
        while number in used_numbers:
            number += 1
        used_numbers.add(number)
        return number

    cm_number = allocate_number()
    v8m_number = allocate_number() if has_v8m_dll else -1
    cm_token = f"TDRV{cm_number}"
    v8m_token = f"TDRV{v8m_number}" if has_v8m_dll else ""

    for index in range(sec_start + 1, sec_end):
        trimmed = lines[index].lstrip(" \t")
        if trimmed.startswith("CPUDLL"):
            lower = trimmed.lower()
            is_cm3 = "sarmcm3.dll" in lower
            is_v8m = "sarmv8m.dll" in lower
            add_token = cm_token if is_cm3 else (v8m_token if is_v8m and has_v8m_dll else "")
            if not add_token:
                continue
            left = lines[index].find("(")
            right = lines[index].find(")", left if left >= 0 else 0)
            if left < 0 or right < left:
                continue
            inside = lines[index][left + 1 : right]
            if inside:
                inside += ","
            inside += add_token
            lines[index] = lines[index][: left + 1] + inside + lines[index][right:]

    insert_at = last_tdrv_line + 1
    additions = [
        f'{cm_token}=ESP_WLE\\ESP_WLE_AGDI.dll("ESP-WLE-Debug")',
    ]
    if has_v8m_dll:
        additions.append(
            f'{v8m_token}=ESP_WLE\\ESP_WLE_AGDI_V8M.dll("ESP-WLE-Debug ARMv8-M")'
        )
    lines[insert_at:insert_at] = additions
    return sec_end + len(additions)


def _modify_tools_ini(ini_path: Path, install_mode: bool, has_v8m_dll: bool) -> None:
    try:
        raw = ini_path.read_bytes()
    except OSError as exc:
        raise KeilError(f"无法读取 {ini_path}") from exc
    text = raw.decode("latin-1")
    lines, eol, trailing_newline = _split_text_lines(text)

    touched_sections = 0
    index = 0
    while index < len(lines):
        trimmed = lines[index].lstrip(" \t")
        if trimmed.startswith("["):
            right = trimmed.find("]")
            section_name = trimmed[1:right] if right >= 0 else ""
            sec_end = index + 1
            while sec_end < len(lines):
                next_trimmed = lines[sec_end].lstrip(" \t")
                if next_trimmed.startswith("["):
                    break
                sec_end += 1
            if section_name in ("ARM", "ARMADS"):
                if install_mode:
                    sec_end = _add_section_esp_wle(
                        lines, index, sec_end, has_v8m_dll
                    )
                else:
                    sec_end = _clean_section_esp_wle(lines, index, sec_end)
                touched_sections += 1
            index = sec_end
        else:
            index += 1
    if install_mode and touched_sections == 0:
        raise KeilError("TOOLS.INI 中未找到 [ARM] 或 [ARMADS] 配置段")

    output = eol.join(lines)
    if trailing_newline:
        output += eol
    try:
        ini_path.write_bytes(output.encode("latin-1"))
    except OSError as exc:
        raise KeilError(
            f"无法写入 {ini_path}（请关闭 Keil 或以管理员权限运行）"
        ) from exc


def install_debugger(
    raw_root: str, embedded_dll_bytes: bytes
) -> tuple[bool, str]:
    """Deploy the 32-bit wireless driver and register ESP-WLE-Debug in Keil."""
    root = normalize_root(raw_root)
    root_path = Path(root)
    ini_path = root_path / "TOOLS.INI"
    src_agdi = root_path / "ARM" / "BIN" / "CMSIS_AGDI.dll"
    src_agdi_v8m = root_path / "ARM" / "BIN" / "CMSIS_AGDI_V8M.dll"
    src_dap_core = root_path / "ARM" / "BIN" / "CMSIS_DAP.dll"
    dst_dir = root_path / "ARM" / "ESP_WLE"

    if not _file_exists(ini_path):
        return False, f"未找到 {ini_path}"
    if not _file_exists(src_agdi) or not _file_exists(src_dap_core):
        return False, "未找到 Keil 原生 ARM\\BIN\\CMSIS_AGDI.dll 或 CMSIS_DAP.dll"
    if not embedded_dll_bytes or len(embedded_dll_bytes) < 1024:
        return False, "内嵌 32 位无线驱动资源无效"
    try:
        dst_dir.mkdir(parents=True, exist_ok=True)
        if not _dir_exists(dst_dir):
            return False, f"无法创建目录 {dst_dir}（请检查写入权限）"
        shutil.copyfile(src_agdi, dst_dir / "ESP_WLE_AGDI.dll")
        has_v8m = _file_exists(src_agdi_v8m)
        if has_v8m:
            shutil.copyfile(src_agdi_v8m, dst_dir / "ESP_WLE_AGDI_V8M.dll")
        shutil.copyfile(src_dap_core, dst_dir / "CMSIS_DAP_CORE.dll")
        (dst_dir / "CMSIS_DAP.dll").write_bytes(embedded_dll_bytes)
    except OSError as exc:
        return False, (
            "无法部署驱动文件（若 Keil 正在运行请先关闭 Keil，并检查写入权限）："
            + str(exc)
        )

    try:
        _modify_tools_ini(ini_path, True, has_v8m)
    except KeilError as exc:
        return False, str(exc)
    return True, "已成功向 Keil 添加「ESP-WLE-Debug」调试器！"


def remove_debugger(raw_root: str) -> tuple[bool, str]:
    """Unregister ESP-WLE-Debug and remove ARM\\ESP_WLE without residue."""
    root = normalize_root(raw_root)
    root_path = Path(root)
    ini_path = root_path / "TOOLS.INI"
    dst_dir = root_path / "ARM" / "ESP_WLE"
    if not _file_exists(ini_path):
        return False, f"未找到 {ini_path}"
    try:
        _modify_tools_ini(ini_path, False, False)
    except KeilError as exc:
        return False, str(exc)

    if _dir_exists(dst_dir):
        try:
            shutil.rmtree(dst_dir)
        except OSError as exc:
            return False, (
                "TOOLS.INI 配置已清理，但 ARM\\ESP_WLE 无法完全删除"
                "（可能正被 Keil 占用，请关闭 Keil 后再试）："
                + str(exc)
            )
        if _dir_exists(dst_dir):
            return False, (
                "TOOLS.INI 配置已清理，但 ARM\\ESP_WLE 仍被占用，"
                "请关闭 Keil 后再点一次彻底删除文件"
            )
    return True, "已从 Keil 彻底删除「ESP-WLE-Debug」，未留下驱动文件！"


def update_fallback_target(
    raw_root: str, ip: str, dap_port: int, device_name: str
) -> None:
    """Maintain ARM\\ESP_WLE\\last_target.txt for the standalone bridge driver."""
    dst_dir = Path(normalize_root(raw_root)) / "ARM" / "ESP_WLE"
    if not _dir_exists(dst_dir):
        return
    target_file = dst_dir / "last_target.txt"
    try:
        if not ip:
            if target_file.exists():
                target_file.unlink()
        else:
            target_file.write_text(f"{ip}:{dap_port}:{device_name}\n", encoding="utf-8")
    except OSError:
        pass
