"""Readable grouped intrinsic text; LPTS is only an offline reference encoding."""
import hashlib
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'content/tools'))
from json_objects import TEXT_V1_SCHEMA as SCHEMA, fixed_text_line_pair, load_fixed_text_json
from json_objects import text_v1_entries, unique_json_object
from json_objects import encode_utf8_json as encode_document
from locked_file import read_locked_file
from string_pair_tables import compile_pairs, format_signature

COMPLETE = ROOT / 'content/th08/source/fixed-text-json'
RESOURCES = {k: 'lilypatch/th08/' + k for k in ('hardcoded', 'spells')}
HARDCODED_PRIMARY = 'music-locked-1'


def player_spell(key):
    return key == 'bomb-reimu' or '-bomb-' in key or key in ('th08-spell-dissolve', 'th08-spell-resurrection')

def menu_description(entry):
    return entry.get('route') == 1 and int(entry['call_rva'], 16) in (0x67911, 0x684D0, 0x698DF)

def statistics(entry):
    return entry.get('direct_center_call') or int(entry.get('call_rva', '0'), 16) in (
        0x5610E, 0x57954, 0x579C2, 0x57A05, 0x57AA5, 0x57B7E, 0x57BE5, 0x57C4C)


def fixed_keys_profile(tables):
    entries = [entry for entry, _ in tables]
    groups = {
        'kFixedHardcodedKeys': [e['id'] for e in entries if not player_spell(e['id'])] + ['window-title'],
        'kFixedPlayerSpellKeys': [e['id'] for e in entries if player_spell(e['id'])],
    }
    header = '#pragma once\n#include <array>\n#include <string_view>\nnamespace lilypatch::th08 {\n'
    for name, keys in groups.items():
        header += f'constexpr std::array<std::string_view,{len(keys)}> {name}={{' + ','.join(f'"{key}"' for key in keys) + '};\n'
    return header + '}\n'


def document_kind(entry, kind):
    return 'spells' if kind == 'hardcoded' and player_spell(entry['id']) else kind




def read_document(payload, kind):
    doc = load_fixed_text_json(payload, size_error='invalid fixed-text JSON size/BOM')
    entries = text_v1_entries(doc, 'th08_100d', RESOURCES[kind])
    if entries is None or not 0 < len(entries) <= 1024:
        raise ValueError('unsupported fixed-text document')
    for key, row in entries.items():
        if not isinstance(key, str) or not key or '\0' in key or fixed_text_line_pair(row) is None:
            raise ValueError('invalid fixed-text entry')
    return doc



def selector(entry, kind):
    if kind == 'hardcoded':
        return entry['id']
    roles = ('name', 'owner', 'comment1', 'comment2', 'name_format', 'owner_format')
    role = entry.get('role', 0)
    return roles[role] + (f'-{entry["card_id"]:03}' if role < 4 else '')


def asset_for(entry, kind):
    key = selector(entry, kind)
    if kind == 'hardcoded':
        if player_spell(key):
            return RESOURCES['spells'] + '/player/' + key + '.json'
        return RESOURCES[kind] + ('.json' if key == HARDCODED_PRIMARY else '/' + key + '.json')
    if 'role' in entry and entry['role'] == 0 and entry['card_id'] == 0:
        return RESOURCES[kind] + '.json'
    return RESOURCES[kind] + ('/menu/' if 'role' in entry else '/hud/') + key + '.json'


def literal(entry, kind):
    if kind == 'hardcoded' and entry['id'] == 'window-title':
        return False
    return 'route' not in entry if kind == 'hardcoded' else entry.get('role', 0) < 4


def decode_reference(table):
    if table[:12] != b'LPTS\x01\0\0\0\x01\0\0\0':
        raise ValueError('expected one offline reference pair')
    n, m = struct.unpack_from('<II', table, 12)
    if 20 + n + m != len(table):
        raise ValueError('reference pair size mismatch')
    return table[20:20+n].decode('cp932'), table[20+n:].decode('cp936')


def validate_original(entry, before):
    raw_before = before.encode('cp932')
    if raw_before.decode('cp932') != before:
        raise ValueError('fixed-text original encoding mismatch')
    # A full 64-byte menu comment has no terminator in its original record.
    raw = raw_before + (b'\0' if len(raw_before) < entry['original_length'] else b'')
    if len(raw) != entry['original_length'] or hashlib.sha256(raw).hexdigest().upper() != entry['original_sha256']:
        raise ValueError('fixed-text original guard mismatch')


def spell_reference(entry, row):
    before, after = row['original_lines'][0], row['translated_lines'][0]
    validate_original(entry, before)
    is_literal = literal(entry, 'spells')
    role = entry.get('role', 0)
    limit = 47 if role < 2 else 131 if role < 4 else 63
    validate_spell_literal(after, limit)
    if format_signature(before) != format_signature(after.replace('%', '%%') if is_literal else after):
        raise ValueError('spell format signature mismatch')
    return before, after


def validate_spell_literal(text, limit):
    if not text or any(ord(c) < 32 or ord(c) == 127 for c in text) or len(text.encode('utf-16-le')) // 2 > limit:
        raise ValueError('spell Unicode capacity/control mismatch')


def player_spell_reference(entry, row):
    before, after = row['original_lines'][0], row['translated_lines'][0]
    validate_original(entry, before)
    route = (5, 0x1608A) if entry['id'] == 'th08-spell-resurrection' else (0, 0x15E7A)
    if (entry.get('route', 0), int(entry['call_rva'], 16)) != route or '%' in before:
        raise ValueError('invalid player spell literal or caller')
    validate_spell_literal(after, entry.get('maximum', 63))
    return before, after


def menu_description_reference(entry, row):
    before, after = row['original_lines'][0], row['translated_lines'][0]
    validate_original(entry, before)
    if not menu_description(entry) or entry['original_length'] > 72 or '%' in before:
        raise ValueError('invalid menu description original or caller')
    validate_spell_literal(after, entry['maximum'])
    return before, after


def menu_description_needs_unicode(tables, document):
    for entry, _ in tables:
        if not menu_description(entry):
            continue
        text = document['entries'][entry['id']]['translated_lines'][0]
        try:
            legacy = text.encode('cp936')
        except UnicodeEncodeError:
            return True
        if '%' in text or len(legacy) > 71 or legacy.decode('cp936') != text:
            return True
    return False

def statistics_reference(entry, row):
    before, after = row['original_lines'][0], row['translated_lines'][0]
    validate_original(entry, before)
    validate_spell_literal(after, entry.get('maximum', 63))
    if format_signature(before) != format_signature(after):
        raise ValueError('statistics format signature mismatch')
    return before, after


def statistics_needs_unicode(tables, document):
    for entry, _ in tables:
        if not statistics(entry):
            continue
        try:
            reference_table(entry, 'hardcoded', document['entries'][entry['id']])
        except ValueError:
            return True
    return False


def hardcoded_reference(entry, row):
    before, after = row['original_lines'][0], row['translated_lines'][0]
    validate_original(entry, before)
    allowed_controls = '\r\n' if entry.get('route') in (2, 4) else ''
    if (any((ord(c) < 32 and c not in allowed_controls) or ord(c) == 127 for c in after) or
            len(after.encode('utf-16-le')) // 2 > entry.get('maximum', 63)):
        raise ValueError('fixed-text Unicode capacity/control mismatch')
    signature = format_signature(before)
    if signature and format_signature(after) != signature:
        raise ValueError('fixed-text format signature mismatch')
    return before, after


def hardcoded_needs_unicode(tables, document):
    for entry, _ in tables:
        if player_spell(entry['id']) or menu_description(entry) or statistics(entry):
            continue
        try:
            reference_table(entry, 'hardcoded', document['entries'][entry['id']])
        except ValueError:
            return True
    return False


def spell_minimum(document):
    minimum = '0.1.3'
    for key, row in document['entries'].items():
        text = row['translated_lines'][0]
        player = player_spell(key)
        if player and key != 'bomb-reimu' and '%' in text:
            return '0.1.9'
        if key.endswith('_format'):
            limit = 63
        else:
            limit = (63 if key == 'bomb-reimu' else 131) if player else (131 if key.startswith('comment') else 47)
            text = text.replace('%', '%%')
        try:
            legacy = text.encode('cp936')
            compatible = len(legacy) <= limit and legacy.decode('cp936') == text
        except UnicodeEncodeError:
            compatible = False
        if not compatible:
            if player:
                return '0.1.9'
            minimum = '0.1.8'
    return minimum


def reference_table(entry, kind, row):
    before, human = row['original_lines'][0], row['translated_lines'][0]
    allow_newlines = kind == 'hardcoded' and entry.get('route') in (2, 4)
    if any((ord(c) < 32 and not (allow_newlines and c in '\r\n')) or ord(c) == 127 for c in human):
        raise ValueError('invalid fixed-text control character')
    after = human.replace('%', '%%') if literal(entry, kind) else human
    compare_format = not (kind == 'hardcoded' and entry['id'] == 'window-title')
    if compare_format and format_signature(before) != format_signature(after):
        raise ValueError('fixed-text format signature mismatch')
    limit = entry.get('maximum', 63) if kind == 'hardcoded' else (47 if entry.get('role', 0) < 2 else 131 if entry['role'] < 4 else 63)
    encoded = after.encode('cp936')
    if encoded.decode('cp936') != after or len(encoded) > limit:
        raise ValueError('fixed-text encoding/capacity mismatch')
    validate_original(entry, before)
    return compile_pairs([[(before, after)]], maximum_bytes=1023, preserve_whitespace=True)[0]


def group_tables(groups, documents=None):
    """Keep per-field guards/aliases while delivering exactly two JSON Blobs."""
    generated, by_document = {}, {}
    for kind, tables in groups.items():
        for entry, table in tables:
            entries = by_document.setdefault(document_kind(entry, kind), {})
            if isinstance(table, tuple):
                before, after = table
            else:
                before, after = decode_reference(table)
                if literal(entry, kind):
                    after = after.replace('%%', '%')
            key = selector(entry, kind)
            row = dict(original_lines=[before], translated_lines=[after])
            if key in entries and entries[key] != row:
                raise ValueError('HUD/menu text disagrees')
            entries[key] = row
    for kind, entries in by_document.items():
        if kind == 'hardcoded':
            from window_title_compile import validate_caption
            row = read_document((COMPLETE / 'hardcoded.json').read_bytes(), 'hardcoded')['entries']['window-title']
            validate_caption(row)
            entries['window-title'] = row
        if kind == 'spells':
            def order(key):
                if player_spell(key):
                    return (1000, key)
                return (int(key.rsplit('-', 1)[1]), ('name', 'owner', 'comment1', 'comment2').index(key.rsplit('-', 1)[0])) if '-' in key else (999, key)
            entries = dict(sorted(entries.items(), key=lambda p: order(p[0])))
        else:
            entries = dict(sorted(entries.items()))
        doc = dict(schema=SCHEMA, target_id='th08_100d', resource=RESOURCES[kind], entries=entries)
        data = documents[kind] if documents is not None else encode_document(doc)
        generated[kind] = data
    return bind_documents(groups, generated)


def bind_documents(groups, documents):
    """Bind the owned JSON to the exact aliases and original-field guards."""
    from window_title_compile import validate_caption
    keys = {}
    for kind, tables in groups.items():
        for entry, _ in tables:
            keys.setdefault(document_kind(entry, kind), set()).add(selector(entry, kind))
    if 'hardcoded' in keys:
        keys['hardcoded'].add('window-title')
    if set(keys) != set(documents):
        raise ValueError('fixed-text document set mismatch')
    parsed = {kind: read_document(data, kind) for kind, data in documents.items()}
    for kind, expected in keys.items():
        if set(parsed[kind]['entries']) != expected:
            raise ValueError('fixed-text document coverage mismatch')
    if 'hardcoded' in parsed:
        validate_caption(parsed['hardcoded']['entries']['window-title'])
    result = {}
    for kind, tables in groups.items():
        result[kind] = []
        for entry, _ in tables:
            owner = document_kind(entry, kind)
            data = documents[owner]
            selected = parsed[owner]
            row = selected['entries'][selector(entry, kind)]
            if kind == 'spells':
                spell_reference(entry, row)
            elif owner == 'spells':
                player_spell_reference(entry, row)
            elif menu_description(entry):
                menu_description_reference(entry, row)
            elif statistics(entry):
                statistics_reference(entry, row)
            else:
                hardcoded_reference(entry, row)
            result[kind].append((dict(entry, asset=asset_for(entry, kind)), data))
    return result, documents


def locked_documents(source=COMPLETE):
    if source.is_symlink():
        raise ValueError('fixed-text source link rejected')
    manifest = json.loads((source / 'source-manifest.json').read_text('utf-8'), object_pairs_hook=lambda pairs: unique_json_object(pairs, duplicate_key_error='duplicate JSON key'))
    if manifest.get('schema') != 'lilypatch.th08.fixed-text-source.v1' or manifest.get('target_id') != 'th08_100d':
        raise ValueError('unsupported fixed-text source lock')
    if {p.name for p in source.iterdir()} != {'hardcoded.json', 'spells.json', 'source-manifest.json'}:
        raise ValueError('unexpected fixed-text source file')
    documents = {}
    for kind in RESOURCES:
        identity = manifest['documents'][kind]
        if not isinstance(identity, dict) or identity.keys() != {'bytes', 'sha256'}:
            raise ValueError('invalid fixed-text document identity')
        data = read_locked_file(source / (kind + '.json'), identity['bytes'], identity['sha256'])
        read_document(data, kind)
        documents[kind] = data
    return manifest, documents


CONTRACT = ROOT / 'game-adapters/legacy/th08/content-contract-v1.json'
CONTRACT_LENGTH = 44675
CONTRACT_SHA256 = 'de2d6c0c5e9f5ad988f64445011fa97c7727109a100bf27614fbfdd328aa28d1'


def load_contract(path):
    return json.loads(read_locked_file(path, CONTRACT_LENGTH, CONTRACT_SHA256))


def contract_tables(contract, manifest, documents, *, upstream_lock=None, inherited_snapshot=None):
    from spell_import import reference_spells
    from window_title_compile import guard
    if guard() != contract['window_title']:
        raise ValueError('original window title differs from the reviewed adapter')
    names, menu = reference_spells(manifest, documents, upstream_lock=upstream_lock,
                                  inherited_snapshot=inherited_snapshot, executable=contract['executable'])
    hardcoded = [(entry, None) for entry in contract['hardcoded']]
    selected, _ = bind_documents({'hardcoded': hardcoded, 'spells': names + menu}, documents)
    return selected


def refresh_lock(executable=None, *, contract=CONTRACT):
    """Explicit source-edit operation; validates before changing any bytes."""
    from hardcoded_compile import build_table_groups, load_json
    from spell_import import reference_spells
    from translation_source import read_inherited_snapshot
    source = COMPLETE
    manifest = json.loads((source / 'source-manifest.json').read_text('utf-8'), object_pairs_hook=lambda pairs: unique_json_object(pairs, duplicate_key_error='duplicate JSON key'))
    documents = {kind: encode_document(read_document((source / (kind + '.json')).read_bytes(), kind)) for kind in RESOURCES}
    if executable is None:
        contract_tables(load_contract(contract), manifest, documents)
    else:
        exe = executable.read_bytes()
        inherited_snapshot = read_inherited_snapshot()
        recipes = (load_json(ROOT / 'content/th08' / name)
                   for name in ('hardcoded.json', 'music-locked.json', 'hardcoded-additional.json'))
        groups = build_table_groups(exe, recipes, inherited_snapshot=inherited_snapshot)
        hardcoded = [entry for group in groups for entry in group]
        names, menu = reference_spells(manifest, documents, inherited_snapshot=inherited_snapshot)
        group_tables({'hardcoded': hardcoded, 'spells': names + menu}, documents)
    manifest['documents'] = {kind: dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest()) for kind, data in documents.items()}
    # Atomic per file; a partial interruption fails closed at the next build.
    from atomic_file import write_atomic
    for kind, data in documents.items():
        write_atomic(source / (kind + '.json'), data)
    write_atomic(source / 'source-manifest.json', encode_document(manifest))


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh-lock', action='store_true', required=True)
    evidence = parser.add_mutually_exclusive_group()
    evidence.add_argument('--exe', type=Path, help='repeat the native audit using the exact EXE')
    evidence.add_argument('--contract', type=Path, default=CONTRACT, help='reviewed content contract')
    args = parser.parse_args()
    refresh_lock(args.exe, contract=args.contract)
    print('Two grouped fixed-text documents validated; own-source locks refreshed.')
