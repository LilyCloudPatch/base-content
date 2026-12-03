"""Bounded reads for MSG entry tables and records."""
from struct import Struct, unpack_from

_OFFSET = Struct('<I')
_FLAGGED_ENTRY = Struct('<II')
_HEADER = Struct('<HBB')


def _entry_table_extent(data, stride):
    if len(data) < _OFFSET.size + stride:
        raise ValueError('truncated MSG entry table')
    count, = _OFFSET.unpack_from(data)
    header = _OFFSET.size + stride * count
    if not count or header > len(data):
        raise ValueError('invalid MSG entry count')
    return count, header


def _check_entry_offsets(offsets, header, length):
    if not offsets or min(offsets) != header or max(offsets) >= length:
        raise ValueError('invalid MSG entry offset')


def read_dense_msg_entries(data):
    """Return the first record offset and logical offsets, retaining aliases."""
    count, header = _entry_table_extent(data, _OFFSET.size)
    offsets = unpack_from(f'<{count}I', data, _OFFSET.size)
    _check_entry_offsets(offsets, header, len(data))
    return header, offsets


def read_flagged_msg_entries(data, *, allow_empty=False):
    """Return the first record offset and ordered (offset, flags) pairs."""
    _, header = _entry_table_extent(data, _FLAGGED_ENTRY.size)
    entries = list(_FLAGGED_ENTRY.iter_unpack(memoryview(data)[_OFFSET.size:header]))
    offsets = {offset for offset, _ in entries if offset or not allow_empty}
    _check_entry_offsets(offsets, header, len(data))
    return header, entries


def iter_msg_records(data, start):
    if not 0 <= start <= len(data):
        raise ValueError('MSG record start outside resource')
    at = start
    while at < len(data):
        payload = at + _HEADER.size
        if payload > len(data):
            raise ValueError('truncated MSG record header')
        tick, opcode, length = _HEADER.unpack_from(data, at)
        end = payload + length
        if end > len(data):
            raise ValueError('MSG payload crosses resource boundary')
        yield at, tick, opcode, length
        at = end
