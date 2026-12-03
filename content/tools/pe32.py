"""Read-only x86 PE section metadata and file-backed RVA ranges."""
import struct
from typing import NamedTuple


class Section(NamedTuple):
    name: str
    virtual_size: int
    rva: int
    size: int
    raw: int


def parse_pe32(data: bytes) -> tuple[int, list[Section]]:
    if len(data) < 64 or data[:2] != b"MZ":
        raise ValueError("invalid DOS header")
    pe, = struct.unpack_from("<I", data, 60)
    if pe < 64 or pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("invalid PE header")
    machine, count = struct.unpack_from("<HH", data, pe + 4)
    optional_size, = struct.unpack_from("<H", data, pe + 20)
    optional = pe + 24
    table = optional + optional_size
    if optional_size < 64 or table + count * 40 > len(data):
        raise ValueError("truncated PE sections")
    if machine != 0x14C or struct.unpack_from("<H", data, optional)[0] != 0x10B:
        raise ValueError("requires PE32 x86")
    image_base, = struct.unpack_from("<I", data, optional + 28)
    sections = []
    for i in range(count):
        at = table + i * 40
        name = data[at:at + 8].rstrip(b"\0").decode("ascii")
        virtual_size, rva, size, raw = struct.unpack_from("<IIII", data, at + 8)
        if raw + size > len(data):
            raise ValueError("section exceeds file")
        sections.append(Section(name, virtual_size, rva, size, raw))
    return image_base, sections


def pe_file_sections(data):
    _, sections = parse_pe32(data)
    return [section[1:] for section in sections]


def rva_file_span(sections, rva: int, length: int = 1) -> tuple[int, int]:
    if length < 0:
        raise ValueError("negative RVA read length")
    for _, start, size, raw in sections:
        delta = rva - start
        if 0 <= delta and delta + length <= size:
            return raw + delta, raw + size
    raise ValueError("RVA is not file backed")


def read_rva_bytes(data: bytes, rva: int, length: int) -> bytes:
    _, sections = parse_pe32(data)
    at, _ = rva_file_span((section[1:] for section in sections), rva, length)
    return data[at:at + length]
