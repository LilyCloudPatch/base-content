"""Shared, strict compiler for declarative CP932 -> CP936 string-pair tables."""
import argparse
import json
from pathlib import Path
import re
import struct
from atomic_file import write_atomic
from json_objects import unique_json_object

def read_pairs(path, encoding):
    if encoding == 'miaoyu-utf16le':
        lines = path.read_bytes().decode('utf-16-le').lstrip('\ufeff').splitlines()
        pairs, pending = [], None
        for line in lines:
            if not line:
                continue
            if line.startswith('●') and pending is None:
                pending = line[1:]
            elif line.startswith('○') and pending is not None:
                pairs.append((pending, line[1:]))
                pending = None
            else:
                raise ValueError('invalid translation marker sequence')
        if pending is not None or not pairs:
            raise ValueError('incomplete translation source')
        return pairs
    if encoding != 'utf8-json':
        raise ValueError('source encoding must be explicit')
    document = json.loads(path.read_text('utf-8-sig'), object_pairs_hook=lambda pairs: unique_json_object(pairs, duplicate_key_error='duplicate translation source key'))
    if not isinstance(document, dict):
        raise ValueError('expected translation object')
    return list(document.items())

def format_signature(text):
    # Validate argument order/types only. This compiler never evaluates printf
    # templates or declares that a game formatter is hooked.
    result, at = [], 0
    pattern = re.compile(r'%[-+ #0]*(?:[0-9]+|\*)?(?:\.(?:[0-9]+|\*))?(?:hh|ll|[hlL])?[diuoxXfFeEgGaAcsp]')
    while at < len(text):
        if text[at] != '%':
            at += 1
        elif text[at:at+2] == '%%':
            at += 2
        else:
            hit = pattern.match(text, at)
            if not hit:
                raise ValueError('unsupported or unsafe printf placeholder')
            result.append(hit.group())
            at = hit.end()
    return result

def compile_pairs(groups, magic=b'LPTS', maximum_bytes=1024, *, preserve_whitespace=False):
    seen, rows, skipped = {}, [], 0
    for pairs in groups:
        for original, translation in pairs:
            if (not isinstance(original, str) or not isinstance(translation, str) or
                    not original or (not preserve_whitespace and not original.strip()) or '\0' in original + translation):
                raise ValueError('invalid string pair')
            if not translation or (not preserve_whitespace and not translation.strip()):
                skipped += 1
                continue
            if original in seen:
                if seen[original] != translation:
                    raise ValueError('conflicting string translation')
                continue
            if format_signature(original) != format_signature(translation):
                raise ValueError('printf argument mismatch')
            before, after = original.encode('cp932'), translation.encode('cp936')
            if (before.decode('cp932') != original or after.decode('cp936') != translation or
                    not 0 < len(before) <= maximum_bytes or not 0 < len(after) <= maximum_bytes):
                raise ValueError('string encoding roundtrip or length failed')
            seen[original] = translation
            rows.append(struct.pack('<II', len(before), len(after)) + before + after)
    if not rows or len(rows) > 4096 or len(magic) != 4:
        raise ValueError('invalid table identity or coverage')
    return magic + struct.pack('<II', 1, len(rows)) + b''.join(rows), skipped

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, action='append', required=True)
    parser.add_argument('--encoding', choices=['utf8-json', 'miaoyu-utf16le'], required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    blob, skipped = compile_pairs([read_pairs(path, args.encoding) for path in args.source])
    if args.output.resolve() in [path.resolve() for path in args.source]:
        raise ValueError('output would overwrite translation source')
    write_atomic(args.output, blob)
    print(json.dumps(dict(entries=struct.unpack_from('<I', blob, 8)[0], skipped=skipped)))
