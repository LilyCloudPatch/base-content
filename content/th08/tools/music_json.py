"""TH08 music-room UTF-8 source; native text is an explicit offline oracle."""
import argparse
import hashlib
import json
from pathlib import Path
from music_compile import ROOT, parse_music
from cpp_profile import sha256_byte_list
from fixed_text_json import encode_document
from functools import partial
from json_objects import is_unicode_literal, text_v1_entries, unique_json_object
from locked_file import read_locked_file, read_sized_file
from stat import S_ISREG
from atomic_file import write_staged_outputs

unique = partial(unique_json_object, duplicate_key_error='duplicate JSON key')

COMPLETE = ROOT / 'content/th08/source/music-json'
RESOURCE = 'data/sprt/musiccmt.txt'
ASSET = RESOURCE + '.json'


def guard():
    lock = json.loads((ROOT / 'game-adapters/legacy/th08/research/input-lock.json').read_bytes())
    return next(r for r in lock['resources'] if r['file_name'] == 'musiccmt.txt')


def original_tracks(original):
    locked = guard()
    if (len(original), hashlib.sha256(original).hexdigest().upper()) != (locked['byte_length'], locked['sha256']):
        raise ValueError('music original identity mismatch')
    tracks = parse_music(original)
    if len(tracks) != 21:
        raise ValueError('music original track count mismatch')
    return [dict(id=f'track-{i:02}', path=t.path,
                 original_lines=[f.data.decode('cp932') for f in t.fields])
            for i, t in enumerate(tracks, 1)]


def validate(payload, tracks):
    if not payload or len(payload) > 1024 * 1024 or payload.startswith(b'\xef\xbb\xbf'):
        raise ValueError('music JSON size/BOM rejected')
    doc = json.loads(payload.decode('utf-8'), object_pairs_hook=unique)
    entries = text_v1_entries(doc, 'th08_100d', RESOURCE)
    if entries is None or set(entries) != {t['id'] for t in tracks}:
        raise ValueError('music JSON identity/coverage mismatch')
    for track in tracks:
        row = entries[track['id']]
        if (not isinstance(row, dict) or set(row) != {'original_lines', 'translated_lines'} or
                row['original_lines'] != track['original_lines'] or
                not isinstance(row['translated_lines'], list) or not 2 <= len(row['translated_lines']) <= 8):
            raise ValueError('music JSON original/line count mismatch')
        for text in row['translated_lines']:
            if not is_unicode_literal(text, 4096, allow_empty=True):
                raise ValueError('music JSON text framing rejected')
    return doc


def minimum_launcher_version(doc):
    for row in doc['entries'].values():
        for index,text in enumerate(row['translated_lines']):
            escaped=text.replace('%','%%')
            try:encoded=escaped.encode('cp936')
            except UnicodeError:return '0.1.5'
            if not text or text.startswith('@') or encoded.decode('cp936')!=escaped or len(encoded)>(63 if not index else 127):return '0.1.5'
    return '0.1.3'


def materialize(original, payload):
    tracks = original_tracks(original)
    doc = validate(payload, tracks)
    if minimum_launcher_version(doc)!='0.1.3':raise ValueError('independent native CP936 oracle cannot represent Unicode-only declaration')
    output = bytearray()
    for track in tracks:
        output += b'@' + track['path'].encode('ascii') + b'\r\n'
        for text in doc['entries'][track['id']]['translated_lines']:
            output += text.replace('%', '%%').encode('cp936') + b'\r\n'
        output += b'\r\n'
    return bytes(output)


def load_source(source=COMPLETE, *, verify_payload_lock=True, original_guard=None):
    if source.is_symlink() or {p.name for p in source.iterdir()} != {'musiccmt.txt.json', 'source-manifest.json'}:
        raise ValueError('music source layout rejected')
    if any(p.is_symlink() for p in source.iterdir()):
        raise ValueError('music source link rejected')
    manifest = json.loads((source / 'source-manifest.json').read_bytes(), object_pairs_hook=unique)
    locked = guard() if original_guard is None else original_guard
    if (manifest.get('schema') != 'lilypatch.th08.music-source.v1' or manifest.get('target_id') != 'th08_100d' or
            manifest.get('original_sha256') != locked['sha256'] or manifest.get('original_length') != locked['byte_length']):
        raise ValueError('music source lock mismatch')
    payload_path = source / 'musiccmt.txt.json'
    if verify_payload_lock:
        payload = read_locked_file(payload_path, manifest.get('json_bytes'), manifest.get('json_sha256'))
    else:
        info = payload_path.stat(follow_symlinks=False)
        if not S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            raise ValueError('music JSON size/link rejected')
        payload = read_sized_file(payload_path, info.st_size)
    tracks = manifest['tracks']
    if len(tracks) != 21 or [t['id'] for t in tracks] != [f'track-{i:02}' for i in range(1, 22)]:
        raise ValueError('music source track coverage mismatch')
    validate(payload, tracks)
    return manifest, payload


def profile():
    locked = guard()
    digest = sha256_byte_list(locked['sha256'])
    return ('// Original identity only; final music text/profile is derived in process.\n#pragma once\n'
            '#include "music_profile_types.hpp"\nnamespace lilypatch::th08 {\n'
            f'static constexpr patch_core::Sha256Digest kMusicOriginalDigest{{{digest}}};\n'
            f'static constexpr std::uint32_t kMusicOriginalLength={locked["byte_length"]};\n'
            'static constexpr MusicProfile kMusicProfile{0,{},{},0,{}};\n}\n')


def refresh(original):
    if not original.resolve().is_relative_to(ROOT / 'build/th08'):
        raise ValueError('original must be under build/th08')
    tracks = original_tracks(original.read_bytes())
    manifest, current_payload = load_source(COMPLETE, verify_payload_lock=False)
    doc = validate(current_payload, tracks)
    payload = encode_document(doc)
    validate(payload, tracks)
    locked = guard()
    manifest.update(schema='lilypatch.th08.music-source.v1', target_id='th08_100d',
                    original_sha256=locked['sha256'], original_length=locked['byte_length'],
                    json_sha256=hashlib.sha256(payload).hexdigest(), json_bytes=len(payload), tracks=tracks)
    write_staged_outputs(((COMPLETE / 'musiccmt.txt.json', payload),
                          (COMPLETE / 'source-manifest.json', encode_document(manifest))))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh-lock', action='store_true', required=True)
    parser.add_argument('--original', type=Path, required=True)
    args = parser.parse_args()
    refresh(args.original)
