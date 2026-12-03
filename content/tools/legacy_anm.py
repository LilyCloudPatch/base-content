"""Bounded field reads used by the ANM v2/v3/v4 image readers."""
from struct import Struct

_ENTRY = Struct('<16I')
_TEXTURE = Struct('<4s4HI')
_SPRITE = Struct('<I4f')
_OFFSET = Struct('<I')
ENTRY_SIZE = _ENTRY.size


def read_entry(data, at):
    if not 0 <= at <= len(data) - ENTRY_SIZE:
        raise ValueError('ANM header outside container')
    fields = _ENTRY.unpack_from(data, at)
    next_offset = fields[14]
    end = at + next_offset if next_offset else len(data)
    if not at + ENTRY_SIZE <= end <= len(data):
        raise ValueError('ANM entry outside container')
    return fields, end


def read_name(data, start, end):
    if not 0 <= start < end <= len(data):
        raise ValueError('ANM name outside entry')
    stop = data.index(0, start, end)
    return data[start:stop].decode('ascii'), stop


def read_texture(data, start, end):
    pixels = start + _TEXTURE.size
    if not 0 <= start < pixels <= end <= len(data):
        raise ValueError('THTX header outside entry')
    magic, reserved, fmt, width, height, length = _TEXTURE.unpack_from(data, start)
    if magic != b'THTX' or reserved or pixels + length > end:
        raise ValueError('invalid THTX marker or payload boundary')
    return fmt, width, height, pixels, length


def read_sprite(data, at, end, index, minimum_offset):
    slot = at + ENTRY_SIZE + index * _OFFSET.size
    if index < 0 or not 0 <= at <= slot <= end - _OFFSET.size or end > len(data):
        raise ValueError('ANM sprite slot outside entry')
    offset, = _OFFSET.unpack_from(data, slot)
    if not minimum_offset <= offset <= end - at - _SPRITE.size:
        raise ValueError('ANM sprite outside entry')
    return offset, _SPRITE.unpack_from(data, at + offset)
