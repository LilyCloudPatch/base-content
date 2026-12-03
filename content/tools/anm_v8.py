"""Bounded metadata-only parser for independently verified ANM v8 games."""
import hashlib
import struct

ENTRY_HEADER = 64
PIXEL_BYTES = {1: 4, 3: 2, 5: 2, 7: 1}


def parse_anm(data: bytes, source: str):
    entries, base = [], 0
    while True:
        if len(data) - base < ENTRY_HEADER:
            raise ValueError('truncated ANM entry')
        version, = struct.unpack_from('<I', data, base)
        if version != 8:
            raise ValueError('unsupported ANM version')
        name_offset, = struct.unpack_from('<I', data, base + 16)
        x, y = struct.unpack_from('<HH', data, base + 20)
        entry_w, entry_h = struct.unpack_from('<HH', data, base + 10)
        texture_offset, = struct.unpack_from('<I', data, base + 28)
        has_data, = struct.unpack_from('<H', data, base + 32)
        next_offset, = struct.unpack_from('<I', data, base + 36)
        remaining = len(data) - base
        if next_offset and not ENTRY_HEADER <= next_offset <= remaining - ENTRY_HEADER:
            raise ValueError('invalid ANM entry chain')
        end = base + next_offset if next_offset else len(data)
        if not ENTRY_HEADER <= name_offset < end - base:
            raise ValueError('invalid ANM name offset')
        name_end = data.find(b'\0', base + name_offset, end)
        if name_end < 0:
            raise ValueError('unterminated ANM name')
        name = data[base + name_offset:name_end].decode('ascii', 'strict')
        slot = None
        if has_data:
            if texture_offset < ENTRY_HEADER or texture_offset + 16 > end - base:
                raise ValueError('invalid THTX offset')
            at = base + texture_offset
            if data[at:at+4] != b'THTX' or data[at+4:at+6] != b'\0\0':
                raise ValueError('invalid THTX header')
            fmt, width, height, size = struct.unpack_from('<HHHI', data, at + 6)
            if (fmt not in PIXEL_BYTES or not 0 < width <= 16384 or not 0 < height <= 16384 or
                    size != width * height * PIXEL_BYTES[fmt] or size > 64 * 1024 * 1024 or
                    at + 16 + size > end):
                raise ValueError('invalid THTX geometry or payload')
            payload = data[at + 16:at + 16 + size]
            slot = dict(format=fmt, width=width, height=height, payload_bytes=size,
                        sha256=hashlib.sha256(payload).hexdigest(), payload=payload,
                        x=x, y=y, entry_width=entry_w, entry_height=entry_h)
        entries.append(dict(source=source, name=name, slot=slot))
        if not next_offset:
            return entries
        base = end
