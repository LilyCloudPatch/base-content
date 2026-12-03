"""Compile the owned TH08 window title; verify the exact EXE and both calls."""
import hashlib
import json
from hardcoded_compile import ROOT, load_json, pe_sections, raw_offset


def identity():
    source = load_json(ROOT/'content/th08/window-title.json')
    if (source['schema'] != 'lilypatch.th08.window-title-identity.v1' or source['target_id'] != 'th08_100d' or
            source['reference_id'] != 'th08' or 'translation' in source or 'preserved_suffix' in source):
        raise ValueError('invalid window title identity')
    raw = source['original'].encode('cp932') + b'\0'
    return source['original'], raw


def guard():
    _, raw = identity()
    return dict(id='window-title', original_length=len(raw),
                original_sha256=hashlib.sha256(raw).hexdigest().upper(), maximum=512)


def validate_caption(row):
    text = row['translated_lines'][0]
    if (row['original_lines'] != [identity()[0]] or not text or
            len(text.encode('utf-16-le')) > 1024 or any(ord(c) < 32 or ord(c) == 127 for c in text)):
        raise ValueError('invalid window title original, controls or UTF-16 capacity')
    return text


def minimum_launcher_version(row):
    text = validate_caption(row)
    try:
        legacy = text.encode('cp936')
    except UnicodeEncodeError:
        return '0.1.7'
    return '0.1.3' if len(legacy) <= 512 and legacy.decode('cp936') == text else '0.1.7'


def profile(exe):
    lock = load_json(ROOT/'game-adapters/legacy/th08/research/hardcoded-text-lock.json')['executable']
    if len(exe) != lock['byte_length'] or hashlib.sha256(exe).hexdigest().upper() != lock['sha256']:
        raise ValueError('window title executable identity mismatch')
    _, raw = identity()
    sections = pe_sections(exe)
    at, _ = raw_offset(sections, 0xB5C30)
    cls, _ = raw_offset(sections, 0xB5C60)
    if exe[at:at+len(raw)] != raw or exe[cls:cls+5] != b'BASE\0':
        raise ValueError('window title/class original mismatch')
    for call in (0x422E7, 0x4234F):
        at, _ = raw_offset(sections, call)
        if exe[at:at+6] != bytes.fromhex('FF1504424B00'):
            raise ValueError('window title original call mismatch')
    literal = ''.join('\\x%02X' % b for b in raw[:-1])
    return ('// Generated from owned window-title.json; no runtime upstream dependency.\n#pragma once\n'
            'namespace lilypatch::th08 {\n'
            f'inline constexpr char kOriginalWindowTitle[]="{literal}";\n'
            '}\n')
