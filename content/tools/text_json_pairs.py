"""Reviewed TH14/TH15 fixed text: UTF-8 source, DB and channel use identical bytes."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
from atomic_file import write_atomic
from string_pair_tables import format_signature
from json_objects import encode_utf8_json as encode
from json_objects import fixed_text_line_pair, load_fixed_text_json, text_v1_entries
from locked_file import read_locked_asset, read_locked_file

CATEGORIES = ('spells', 'hardcoded')
COUNTS = {'th14': (61, 72), 'th15': (60, 14)}




def load(raw):
    return load_fixed_text_json(raw, size_error='invalid fixed text JSON size/BOM')



def source(game):
    if game not in COUNTS:
        raise ValueError('unsupported fixed text target')
    return ROOT / 'content' / game / 'fixed-text-json'


def asset(game, category):
    return f'lilypatch/{game}/{category}.json'


def validate(game, category, raw, profiles):
    entries = text_v1_entries(load(raw), game + '_100b', f'lilypatch/{game}/{category}')
    if entries is None or set(entries) != {p['id'] for p in profiles}:
        raise ValueError('fixed text identity, order or coverage mismatch')
    pairs = []
    for p in profiles:
        if (set(p) != {'id','original','maximum_bytes'} or not re.fullmatch(r'[a-z0-9][a-z0-9_-]*',p['id']) or
                not isinstance(p['original'],str) or type(p['maximum_bytes']) is not int or not 0 < p['maximum_bytes'] <= 1024):
            raise ValueError('invalid adapter-owned text profile')
        pair = fixed_text_line_pair(entries[p['id']])
        if pair is None:
            raise ValueError('invalid fixed text row')
        before, after = pair
        if not after.strip() or before != p['original'] or format_signature(before) != format_signature(after):
            raise ValueError('original or printf signature mismatch')
        data = before.encode('cp932')
        if data.decode('cp932') != before or not 0 < len(data) <= p['maximum_bytes']:
            raise ValueError('original encoding roundtrip/capacity mismatch')
        allowed_controls = '\r\n\t' if p['id'].startswith('message-') else ''
        if (len(after.encode('utf-16-le')) // 2 > p['maximum_bytes'] or
                any((ord(c) < 32 or ord(c) == 127) and c not in allowed_controls for c in after)):
            raise ValueError('Unicode capacity or control character mismatch')
        pairs.append((before, after))
    return pairs


def documents(game, *, refresh=False):
    folder = source(game)
    manifest = folder / 'source-manifest.json'
    if folder.is_symlink() or manifest.is_symlink():
        raise ValueError('source links rejected')
    lock = load(manifest.read_bytes())
    if (set(lock) != {'schema', 'game_id', 'target_id', 'source_snapshots', 'documents', 'excluded'} or
            lock['schema'] != 'lilypatch.fixed-text-source.v1' or lock['game_id'] != game or
            lock['target_id'] != game + '_100b' or set(lock['documents']) != set(CATEGORIES) or
            set(lock['source_snapshots']) != {'spellCard.txt','nonstd.txt'} or
            {p.name for p in folder.iterdir()} != {c + '.json' for c in CATEGORIES} | {'source-manifest.json'}):
        raise ValueError('invalid fixed text source lock')
    result = {}
    native_source = ROOT / 'content' / game / 'source'
    imported = json.loads((native_source / 'source-manifest.json').read_text('utf-8'))
    for name, expected in lock['source_snapshots'].items():
        row = next(r for r in imported['resources'] if r['resource_path'] == name)
        if expected != {'byte_length': row['bytes'], 'sha256': row['sha256']}:
            raise ValueError('fixed text import provenance mismatch')
        try:
            read_locked_asset(native_source / name, expected)
        except ValueError as error:
            raise ValueError('fixed text import provenance mismatch') from error
    for category, expected in zip(CATEGORIES, COUNTS[game]):
        entry = lock['documents'][category]
        if set(entry) != {'sha256', 'byte_length', 'profiles'} or len(entry['profiles']) != expected:
            raise ValueError('fixed text profile coverage mismatch')
        path = folder / (category + '.json')
        if folder.is_symlink() or path.is_symlink():
            raise ValueError('source links rejected')
        if refresh:
            raw = path.read_bytes()
        else:
            try:
                raw = read_locked_file(path, entry['byte_length'], entry['sha256'])
            except ValueError as error:
                raise ValueError('fixed text own-source lock mismatch') from error
        validate(game, category, raw, entry['profiles'])
        if refresh:
            entry.update(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw))
        result[category] = raw
    if refresh:
        write_atomic(manifest, encode(lock))
    return lock, result


def assets(game):
    lock, docs = documents(game)
    return [(dict(resource_path=asset(game, category), source_encoding='UTF-8',
                  sha256=lock['documents'][category]['sha256'].upper()), raw)
            for category, raw in docs.items()]


def pairs(game, category):
    lock, docs = documents(game)
    return validate(game, category, docs[category], lock['documents'][category]['profiles'])


def profile(game):
    lock, _ = documents(game)
    text = '#pragma once\n#include <array>\n#include "fixed_text_json.hpp"\n'
    text += f'namespace lilypatch::{game} {{\n'
    for category in CATEGORIES:
        name = ''.join(word.title() for word in category.split('-'))
        rows = lock['documents'][category]['profiles']
        text += f'inline constexpr char k{name}TextAsset[]="{asset(game, category)}";\n'
        text += f'inline constexpr std::array<new_engine::FixedTextKey,{len(rows)}> k{name}TextKeys={{{{\n'
        for row in rows:
            original = ''.join('\\x%02X' % c for c in row['original'].encode('cp932'))
            multiline = ',true' if row['id'].startswith('message-') else ''
            text += '{"' + row['id'] + '","' + original + '",' + str(row['maximum_bytes']) + multiline + '},\n'
        text += '}};\n'
    return text + '}\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game', choices=tuple(COUNTS), required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--refresh-lock', action='store_true')
    modes.add_argument('--emit-profile', type=Path)
    modes.add_argument('--export', type=Path)
    args = parser.parse_args()
    if args.refresh_lock:
        documents(args.game, refresh=True)
    elif args.emit_profile:
        write_atomic(args.emit_profile, profile(args.game).encode('utf-8'))
    else:
        rows=[]
        for item,raw in assets(args.game):
            name=Path(item['resource_path']).name
            write_atomic(args.export/name,raw)
            rows.append(dict(item,file=str((args.export/name).resolve()),byte_length=len(raw)))
        print(json.dumps(rows))
