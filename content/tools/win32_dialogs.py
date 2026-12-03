"""Bounded extended Win32 dialog parsing and deterministic UTF-16 compilation."""
import struct
from content_source import exact_keys
from content_source import digest as sha


def parse_extended(data):
    if not 26 <= len(data) <= 65536:
        raise ValueError('invalid dialog length')
    at = 0
    def read(fmt):
        nonlocal at
        size = struct.calcsize(fmt)
        if at + size > len(data):
            raise ValueError('truncated dialog')
        values = struct.unpack_from(fmt, data, at)
        at += size
        return values
    def string():
        first, = read('<H')
        if first == 0xffff:
            return read('<H')[0]
        units = bytearray()
        while first:
            units.extend(struct.pack('<H', first))
            first, = read('<H')
        return units.decode('utf-16le')
    version, signature, help_id, extended_style, style, count, x, y, cx, cy = read('<HHIIIHhhhh')
    if version != 1 or signature != 0xffff or not 1 <= count <= 64:
        raise ValueError('unsupported dialog shape')
    if string() != '' or string() != '':
        raise ValueError('menu or custom dialog class unsupported')
    dialog = dict(help_id=help_id, extended_style=extended_style, style=style,
                  x=x, y=y, cx=cx, cy=cy, title=string())
    if not style & 0x40:
        raise ValueError('explicit font required')
    point_size, weight, italic, charset = read('<HHBB')
    dialog['font'] = dict(point_size=point_size, weight=weight, italic=italic,
                          charset=charset, typeface=string())
    controls = []
    for _ in range(count):
        at = (at + 3) & ~3
        help_id, ex, style, x, y, cx, cy, control_id = read('<IIIhhhhI')
        cls, title, extra = string(), string(), read('<H')[0]
        if not isinstance(cls, int) or not isinstance(title, str) or extra:
            raise ValueError('unsupported dialog control')
        controls.append(dict(help_id=help_id, extended_style=ex, style=style, x=x, y=y,
                             cx=cx, cy=cy, id=control_id, class_ordinal=cls, title=title, extra_bytes=0))
    if at != len(data):
        raise ValueError('trailing dialog bytes')
    dialog['controls'] = controls
    return dialog


def compile_dialog(dialog):
    exact_keys(dialog, 'help_id extended_style style x y cx cy title font controls', 'dialog')
    def integer(row, key, lo, hi):
        value = row[key]
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError('invalid dialog integer: ' + key)
        return value
    def string(value):
        if not isinstance(value, str) or not value or '\0' in value:
            raise ValueError('invalid dialog string')
        return value.encode('utf-16le') + b'\0\0'
    font = dialog['font']
    exact_keys(font, 'point_size weight italic charset typeface', 'dialog font')
    controls = dialog['controls']
    if not isinstance(controls, list) or not 1 <= len(controls) <= 64 or not dialog['style'] & 0x40:
        raise ValueError('invalid dialog controls/font style')
    data = bytearray(struct.pack('<HHIIIHhhhh', 1, 0xffff,
        *(integer(dialog, k, 0, 0xffffffff) for k in ('help_id', 'extended_style', 'style')), len(controls),
        *(integer(dialog, k, -32768, 32767) for k in ('x', 'y', 'cx', 'cy'))))
    data.extend(b'\0\0\0\0' + string(dialog['title']))
    data.extend(struct.pack('<HHBB', integer(font, 'point_size', 1, 72), integer(font, 'weight', 0, 1000),
                            integer(font, 'italic', 0, 1), integer(font, 'charset', 0, 255)))
    data.extend(string(font['typeface']))
    ids = set()
    for control in controls:
        exact_keys(control, 'help_id extended_style style x y cx cy id class_ordinal title extra_bytes', 'control')
        control_id = integer(control, 'id', 0, 0xffffffff)
        if control_id in ids:
            raise ValueError('duplicate control ID')
        ids.add(control_id)
        data.extend(bytes((-len(data)) % 4))
        data.extend(struct.pack('<IIIhhhhI',
            *(integer(control, k, 0, 0xffffffff) for k in ('help_id', 'extended_style', 'style')),
            *(integer(control, k, -32768, 32767) for k in ('x', 'y', 'cx', 'cy')), control_id))
        data.extend(struct.pack('<HH', 0xffff, integer(control, 'class_ordinal', 1, 65535)))
        data.extend(string(control['title']))
        data.extend(struct.pack('<H', integer(control, 'extra_bytes', 0, 0)))
    payload = bytes(data)
    if parse_extended(payload) != dialog:
        raise ValueError('dialog compilation/readback mismatch')
    return payload
