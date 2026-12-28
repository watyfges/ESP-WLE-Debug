"""Firmware image loading and Keil FLM (ARM ELF32) flash-algorithm parsing."""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from pathlib import Path


class FirmwareError(ValueError):
    """Invalid HEX/BIN firmware or FLM file."""


@dataclass(slots=True)
class MemorySegment:
    base_addr: int
    data: bytes


@dataclass(slots=True)
class FirmwareImage:
    segments: list[MemorySegment] = field(default_factory=list)
    total_bytes: int = 0
    min_addr: int = 0xFFFFFFFF
    max_addr: int = 0


@dataclass(frozen=True, slots=True)
class FlmCandidate:
    display_name: str
    full_path: str


@dataclass(slots=True)
class FlmSectorRange:
    sector_size: int
    start_offset: int


@dataclass(slots=True)
class ParsedFlmAlgorithm:
    valid: bool = False
    device_name: str = ""
    dev_addr: int = 0x08000000
    dev_size: int = 0
    page_size: int = 256
    val_empty: int = 0xFF
    timeout_prog_ms: int = 1000
    timeout_erase_ms: int = 5000
    sector_ranges: list[FlmSectorRange] = field(default_factory=list)
    ram_image: bytes = b""
    rw_static_base_offset: int = 0
    has_erase_chip: bool = False
    has_verify: bool = False
    fn_init: int = 0
    fn_uninit: int = 0
    fn_erase_chip: int = 0
    fn_erase_sector: int = 0
    fn_program_page: int = 0
    fn_verify: int = 0


def _is_intel_hex_name(path: Path) -> bool:
    return path.suffix.lower() in (".hex", ".ihex")


def _parse_intel_hex(raw: bytes) -> list[MemorySegment]:
    try:
        text = raw.decode("latin-1")
    except Exception as exc:  # latin-1 is total, kept for defensive clarity
        raise FirmwareError("HEX 文件无法读取") from exc

    upper_addr = 0
    segments: list[tuple[int, bytearray]] = []
    got_eof = False
    errors: list[str] = []

    for line_no, original_line in enumerate(text.splitlines(), start=1):
        line = original_line.strip()
        if not line:
            continue
        colon = line.find(":")
        if colon < 0:
            continue
        record = line[colon:]
        if len(record) < 11:
            errors.append(f"HEX 格式错误，第 {line_no} 行")
            break
        try:
            header = bytes.fromhex(record[1:9])
        except ValueError:
            errors.append(f"HEX 格式错误，第 {line_no} 行")
            break
        byte_count, addr_hi, addr_lo, record_type = header
        needed = 11 + byte_count * 2
        if len(record) < needed:
            errors.append(f"HEX 数据长度不匹配，第 {line_no} 行")
            break
        try:
            payload_and_checksum = bytes.fromhex(record[9:needed])
        except ValueError:
            errors.append(f"HEX 十六进制字符无效，第 {line_no} 行")
            break
        payload = payload_and_checksum[:byte_count]
        file_checksum = payload_and_checksum[byte_count]
        if (sum(header) + sum(payload) + file_checksum) & 0xFF:
            errors.append(f"HEX 校验和错误，第 {line_no} 行")
            break
        offset16 = (addr_hi << 8) | addr_lo
        if record_type == 0x00:
            if byte_count == 0:
                continue
            absolute = (upper_addr + offset16) & 0xFFFFFFFF
            if segments and segments[-1][0] + len(segments[-1][1]) == absolute:
                segments[-1][1].extend(payload)
            else:
                segments.append((absolute, bytearray(payload)))
        elif record_type == 0x01:
            got_eof = True
            break
        elif record_type == 0x02 and byte_count == 2:
            upper_addr = (((payload[0] << 8) | payload[1]) << 4) & 0xFFFFFFFF
        elif record_type == 0x04 and byte_count == 2:
            upper_addr = (((payload[0] << 8) | payload[1]) << 16) & 0xFFFFFFFF

    if errors:
        raise FirmwareError(errors[0])
    if not segments:
        raise FirmwareError(
            "HEX 文件中不包含任何有效程序数据" if got_eof else "无效的 Intel HEX 文件"
        )

    segments.sort(key=lambda item: item[0])
    merged: list[MemorySegment] = []
    for base, data in segments:
        if merged and merged[-1].base_addr + len(merged[-1].data) == base:
            merged[-1].data += bytes(data)
        else:
            merged.append(MemorySegment(base, bytes(data)))
    return merged


def load_firmware_file(path: str | os.PathLike[str], bin_base_addr: int = 0x08000000) -> FirmwareImage:
    """Load Intel HEX (multi-segment) or raw binary at ``bin_base_addr``."""
    source = Path(path)
    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise FirmwareError(f"无法打开固件文件: {source}") from exc

    is_hex = _is_intel_hex_name(source)
    if not is_hex:
        stripped = raw.lstrip()
        is_hex = stripped.startswith(b":")

    if is_hex:
        segments = _parse_intel_hex(raw)
    else:
        if not raw:
            raise FirmwareError("BIN 固件文件为空")
        segments = [
            MemorySegment(int(bin_base_addr) & 0xFFFFFFFF, bytes(raw))
        ]

    if not segments:
        raise FirmwareError("固件文件中不包含有效数据")
    image = FirmwareImage(segments=segments)
    image.total_bytes = sum(len(segment.data) for segment in segments)
    image.min_addr = min(segment.base_addr for segment in segments)
    image.max_addr = max(
        segment.base_addr + len(segment.data) for segment in segments
    )
    return image


_ELF32_EHDR = struct.Struct("<16sHHIIIIIHHHHHH")
_ELF32_PHDR = struct.Struct("<IIIIIIII")
_ELF32_SHDR = struct.Struct("<IIIIIIIIII")
_ELF32_SYM = struct.Struct("<IIIBBH")
_FLASH_DEVICE_HEADER = struct.Struct("<H128sHIIIIB3xII")
_FLASH_SECTORS_OFFSET = _FLASH_DEVICE_HEADER.size
_FLASH_DEVICE_FIXED_SIZE = _FLASH_SECTORS_OFFSET + 8


def _c_string_at(blob: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(blob):
        return ""
    end = blob.find(b"\x00", offset)
    if end < 0:
        end = len(blob)
    return blob[offset:end].decode("ascii", errors="replace")


def parse_keil_flm_file(flm_path: str | os.PathLike[str]) -> ParsedFlmAlgorithm:
    """Parse a 32-bit little-endian ARM ELF Keil flash algorithm (.FLM)."""
    path = Path(flm_path)
    try:
        buf = path.read_bytes()
    except OSError as exc:
        raise FirmwareError(f"无法读取 .FLM 文件: {path}") from exc
    if len(buf) < _ELF32_EHDR.size:
        raise FirmwareError(".FLM 文件过小")

    (
        ident,
        e_type,
        e_machine,
        _e_version,
        _e_entry,
        e_phoff,
        e_shoff,
        _e_flags,
        _e_ehsize,
        e_phentsize,
        e_phnum,
        e_shentsize,
        e_shnum,
        e_shstrndx,
    ) = _ELF32_EHDR.unpack_from(buf, 0)
    if (
        ident[:4] != b"\x7fELF"
        or ident[4] != 1
        or ident[5] != 1
        or e_machine != 40
    ):
        raise FirmwareError("不是有效的 32 位 ARM ELF (.FLM) 算法文件")
    if e_shnum == 0 or e_shstrndx >= e_shnum or e_shentsize < _ELF32_SHDR.size:
        raise FirmwareError(".FLM 缺少有效的节头表")
    if e_shoff + e_shnum * e_shentsize > len(buf):
        raise FirmwareError(".FLM Section Header 越界")

    sections: list[tuple[int, ...]] = []
    for index in range(e_shnum):
        offset = e_shoff + index * e_shentsize
        sections.append(_ELF32_SHDR.unpack_from(buf, offset))

    shstr_header = sections[e_shstrndx]
    shstr = buf[shstr_header[4] : shstr_header[4] + shstr_header[5]]
    section_names = [_c_string_at(shstr, s[0]) for s in sections]

    sym_header: tuple[int, ...] | None = None
    str_header: tuple[int, ...] | None = None
    max_exec_end = 0
    rw_static_base_offset = 0
    for index, header in enumerate(sections):
        name = section_names[index]
        if header[1] == 2:  # SHT_SYMTAB
            sym_header = header
            if header[6] < e_shnum:
                str_header = sections[header[6]]
        if name == "PrgData":
            rw_static_base_offset = header[3]
        if name in ("PrgCode", "PrgData"):
            max_exec_end = max(max_exec_end, header[3] + header[5])

    pheaders: list[tuple[int, ...]] = []
    if e_phnum and e_phentsize >= _ELF32_PHDR.size:
        if e_phoff + e_phnum * e_phentsize <= len(buf):
            for index in range(e_phnum):
                pheaders.append(
                    _ELF32_PHDR.unpack_from(buf, e_phoff + index * e_phentsize)
                )
    if max_exec_end == 0 and pheaders:
        max_exec_end = pheaders[0][2] + pheaders[0][5]
    if max_exec_end == 0 or sym_header is None or str_header is None:
        raise FirmwareError(".FLM 缺少 PrgCode 或符号表")
    if max_exec_end > 4 * 1024 * 1024:
        raise FirmwareError(".FLM 执行段大小异常")

    ram_image = bytearray((max_exec_end + 3) & ~3)
    for p_type, p_offset, p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_flags, _p_align in pheaders:
        if p_type != 1 or p_vaddr >= max_exec_end:
            continue
        copy_len = min(p_filesz, max_exec_end - p_vaddr)
        if p_offset + copy_len <= len(buf) and p_vaddr + copy_len <= len(ram_image):
            ram_image[p_vaddr : p_vaddr + copy_len] = buf[p_offset : p_offset + copy_len]

    sym_offset, sym_size = sym_header[4], sym_header[5]
    str_offset, str_size = str_header[4], str_header[5]
    if sym_offset + sym_size > len(buf) or str_offset + str_size > len(buf):
        raise FirmwareError(".FLM 符号表越界")
    strtab = buf[str_offset : str_offset + str_size]
    symbol_count = sym_size // _ELF32_SYM.size

    parsed = ParsedFlmAlgorithm(
        ram_image=bytes(ram_image),
        rw_static_base_offset=rw_static_base_offset,
    )
    has_init = has_uninit = has_erase_sector = has_program_page = has_flash_device = False
    flash_device_vaddr = 0
    flash_device_shndx = 0
    for index in range(symbol_count):
        st_name, st_value, _st_size, _st_info, _st_other, st_shndx = (
            _ELF32_SYM.unpack_from(buf, sym_offset + index * _ELF32_SYM.size)
        )
        name = _c_string_at(strtab, st_name)
        if name == "Init":
            parsed.fn_init = st_value
            has_init = True
        elif name == "UnInit":
            parsed.fn_uninit = st_value
            has_uninit = True
        elif name == "EraseChip":
            parsed.fn_erase_chip = st_value
            parsed.has_erase_chip = True
        elif name == "EraseSector":
            parsed.fn_erase_sector = st_value
            has_erase_sector = True
        elif name == "ProgramPage":
            parsed.fn_program_page = st_value
            has_program_page = True
        elif name == "Verify":
            parsed.fn_verify = st_value
            parsed.has_verify = True
        elif name == "FlashDevice":
            flash_device_vaddr = st_value
            flash_device_shndx = st_shndx
            has_flash_device = True

    if not all(
        (has_init, has_uninit, has_erase_sector, has_program_page, has_flash_device)
    ):
        raise FirmwareError(
            ".FLM 缺少必要的 Flash 编程入口符号 (Init/EraseSector/ProgramPage/FlashDevice)"
        )

    fd_offset: int | None = None
    if flash_device_shndx < len(sections):
        sh = sections[flash_device_shndx]
        delta = flash_device_vaddr - sh[3]
        if 0 <= delta < sh[5] and sh[4] + delta < len(buf):
            fd_offset = sh[4] + delta
    if fd_offset is None:
        for p_type, p_offset, p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_flags, _p_align in pheaders:
            if (
                p_type == 1
                and p_vaddr <= flash_device_vaddr < p_vaddr + p_filesz
            ):
                fd_offset = p_offset + (flash_device_vaddr - p_vaddr)
                break
    if (
        fd_offset is None
        or fd_offset + _FLASH_DEVICE_FIXED_SIZE > len(buf)
    ):
        raise FirmwareError("无法定位 .FLM 中的 FlashDevice 描述表")

    (
        _vers,
        name_raw,
        _dev_type,
        dev_addr,
        dev_size,
        page_size_raw,
        _reserved,
        val_empty,
        to_prog,
        to_erase,
    ) = _FLASH_DEVICE_HEADER.unpack_from(buf, fd_offset)
    parsed.device_name = name_raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")
    parsed.dev_addr = dev_addr
    parsed.dev_size = dev_size
    parsed.page_size = page_size_raw if 0 < page_size_raw <= 4096 else 256
    parsed.val_empty = val_empty if val_empty else 0xFF
    parsed.timeout_prog_ms = max(int(to_prog), 2000)
    parsed.timeout_erase_ms = max(int(to_erase), 6000)

    sector_start = fd_offset + _FLASH_SECTORS_OFFSET
    max_sectors = min(512, max(0, len(buf) - sector_start) // 8)
    for index in range(max_sectors):
        size, address = struct.unpack_from("<II", buf, sector_start + index * 8)
        if size == 0xFFFFFFFF and address == 0xFFFFFFFF:
            break
        if size == 0:
            break
        parsed.sector_ranges.append(FlmSectorRange(size, address))
    if not parsed.sector_ranges:
        parsed.sector_ranges.append(FlmSectorRange(1024, 0))

    parsed.valid = True
    return parsed


def scan_installed_flm_files(keil_root: str | os.PathLike[str] | None) -> list[FlmCandidate]:
    """Find Keil flash algorithms in local CMSIS-Packs and the Keil installation."""
    results: list[FlmCandidate] = []
    seen: set[str] = set()
    roots: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.append(Path(local_app_data) / "Arm" / "Packs")
    if keil_root:
        root = Path(keil_root)
        roots.extend((root / "ARM" / "Flash", root / "ARM" / "PACK"))

    for root in roots:
        if not root.is_dir():
            continue
        base_parts = len(root.parts)
        for current, dirs, files in os.walk(root, followlinks=False):
            current_path = Path(current)
            depth = len(current_path.parts) - base_parts
            if depth >= 7:
                dirs[:] = []
            for filename in files:
                lower = filename.lower()
                if not lower.endswith(".flm") or "_opt.flm" in lower:
                    continue
                full_path = str(current_path / filename)
                if full_path in seen:
                    continue
                seen.add(full_path)
                results.append(FlmCandidate(filename, full_path))
                if len(results) > 400:
                    break
            if len(results) > 400:
                break
    results.sort(key=lambda candidate: candidate.display_name.casefold())
    return results
