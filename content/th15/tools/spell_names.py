"""TH15 spell-name evidence validation, profile generation and JSON base DB build."""
import argparse
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'content/tools'))
from content_source import digest, load_json, load_lock, verify, exact_keys, build
from cpp_profile import sha256_byte_list
from dat_derivation import DAT_HASH, SPELL_ECLS, read_dat_inputs
from json_objects import parse_utf8_json
from rolling_xor import xor_rolling as xor
import text_json_pairs as fixed
import startup_dialog_text

LOCK = ROOT / 'content/th15/spell-names/th15_100b.json'
TABLE = 'lilypatch/th15/spells.json'
SPELL_OPS = (522, 528, 537, 538, 539)
SKIP_LOCK = ROOT / 'content/th15/spell-names/skipgame-th15_100b.json'
PACKAGE_LOCK = ROOT / 'content/th15/packages/thpatch-skipgame/import-lock.json'

def source_pairs():
    _, resources = verify(load_lock(ROOT / 'content/th15/import-lock.json'), ROOT / 'content/th15/source')
    blob = next(blob for item, blob in resources if item['resource_path'] == 'spellCard.txt')
    pairs = parse_utf8_json(blob)
    if len(pairs) != 62:
        raise ValueError('unexpected spell source count')
    for original, translation in pairs.items():
        if not isinstance(translation, str) or not original or not translation or '\0' in original + translation:
            raise ValueError('invalid spell source pair')
        for text, encoding in ((original, 'cp932'), (translation, 'cp936')):
            raw = text.encode(encoding)
            if raw.decode(encoding) != text or len(raw) > 127:
                raise ValueError('spell encoding or game name-buffer limit violated')
    return pairs, digest(blob)

def name_slots(blob):
    if len(blob) < 36 or blob[:4] != b'SCPT':
        raise ValueError('invalid ECL header')
    count = struct.unpack_from('<I', blob, 16)[0]
    table = struct.unpack_from('<I', blob, 8)[0] + struct.unpack_from('<H', blob, 6)[0]
    offsets = struct.unpack_from('<' + str(count) + 'I', blob, table)
    for n, start in enumerate(offsets):
        end = offsets[n+1] if n+1 < count else len(blob)
        if blob[start:start+4] != b'ECLH':
            raise ValueError('invalid ECL sub')
        at = start + 16
        while at < end:
            opcode, size = struct.unpack_from('<HH', blob, at+4)
            if size < 16 or size % 4 or size > end-at:
                raise ValueError('invalid ECL instruction')
            if opcode in SPELL_OPS:
                length = struct.unpack_from('<I', blob, at+28)[0]
                if size != 32+length or not 0 < length <= 128 or length % 4:
                    raise ValueError('invalid spell slot')
                plain = xor(blob[at+32:at+size])
                nul = plain.index(0)
                if any(plain[nul:]):
                    raise ValueError('invalid spell padding')
                yield dict(offset=at, opcode=opcode, spell_id=struct.unpack_from('<i', blob, at+16)[0],
                           difficulty_mask=blob[at+10], name=plain[:nul].decode('cp932'))
            at += size

def slots(blob):
    return (row['name'] for row in name_slots(blob))

def effective_id(opcode, spell_id, difficulty):
    # Independently verified at TH15 VA 0x42C98C--0x42C9B5.
    return spell_id + (difficulty - {537: 0, 538: 1, 539: 2}[opcode] if opcode in (537, 538, 539) else 0)

def derive_skipgame(original, mirror, dat):
    if dat.name != 'th15.dat' or digest(dat.read_bytes()) != DAT_HASH:
        raise ValueError('original DAT identity mismatch')
    document = load_json(LOCK)
    validate_spell_lock(document)
    originals = []
    for archive in document['archives']:
        blob = (original / Path(archive['resource_path']).name).read_bytes()
        if len(blob) != archive['bytes'] or digest(blob) != archive['sha256']:
            raise ValueError('original spell archive mismatch')
        originals.extend((archive['resource_path'], row) for row in name_slots(blob)
                         if row['name'] in {entry['japanese'] for entry in document['entries']})
    entries = []
    package_lock = PACKAGE_LOCK.read_bytes()
    for asset in parse_utf8_json(package_lock)['assets']:
        blob = (mirror / asset['file']).read_bytes()
        if len(blob) != asset['bytes'] or digest(blob).lower() != asset['sha256']:
            raise ValueError('skipgame payload mismatch')
        for row in name_slots(blob):
            if not row['name'].isascii():
                continue
            candidates = []
            for difficulty in range(4):
                if not row['difficulty_mask'] & (1 << difficulty):
                    continue
                hits = [(path, old) for path, old in originals
                        if path[5:9] == asset['resource'][5:9] and old['difficulty_mask'] & (1 << difficulty)
                        and effective_id(old['opcode'], old['spell_id'], difficulty)
                        == effective_id(row['opcode'], row['spell_id'], difficulty)]
                if len(hits) != 1:
                    raise ValueError(f'ambiguous placeholder: {asset["resource"]}, {row}, difficulty {difficulty}')
                candidates.extend(hits)
            if len({old['name'] for _, old in candidates}) != 1 or len({(path, old['offset']) for path, old in candidates}) != 1:
                raise ValueError('placeholder needs different names across difficulties')
            path, old = candidates[0]
            entries.append(dict(resource_path=asset['resource'], instruction_offset=row['offset'],
                                opcode=row['opcode'], spell_id=row['spell_id'], difficulty_mask=row['difficulty_mask'],
                                placeholder=row['name'], japanese=old['name'], original_resource_path=path,
                                original_instruction_offset=old['offset'], original_opcode=old['opcode'],
                                original_spell_id=old['spell_id'], original_difficulty_mask=old['difficulty_mask']))
    result = dict(schema='lilypatch.th15.skipgame-spell-names.v1', target_id='th15_100b',
                  package_lock_sha256=digest(package_lock), entries=entries)
    validate_skipgame(result, document)
    return result

def validate_skipgame(document, spells):
    exact_keys(document, 'schema target_id package_lock_sha256 entries', 'skipgame spell lock')
    package_lock = PACKAGE_LOCK.read_bytes()
    if (document['schema'] != 'lilypatch.th15.skipgame-spell-names.v1' or document['target_id'] != 'th15_100b'
            or document['package_lock_sha256'] != digest(package_lock) or len(document['entries']) != 61):
        raise ValueError('skipgame spell lock identity or coverage mismatch')
    assets = {row['resource']: row for row in parse_utf8_json(package_lock)['assets']}
    archives = {row['resource_path']: row for row in spells['archives']}
    names = {row['japanese'] for row in spells['entries']}
    seen, counts = set(), {}
    for row in document['entries']:
        exact_keys(row, 'resource_path instruction_offset opcode spell_id difficulty_mask placeholder japanese '
                       'original_resource_path original_instruction_offset original_opcode original_spell_id original_difficulty_mask', 'placeholder')
        path, original_path = row['resource_path'], row['original_resource_path']
        if path not in assets or original_path not in archives or path[5:9] != original_path[5:9] or row['japanese'] not in names:
            raise ValueError('placeholder path or translation source mismatch')
        for offset, length in ((row['instruction_offset'], assets[path]['bytes']),
                               (row['original_instruction_offset'], archives[original_path]['bytes'])):
            if type(offset) is not int or offset < 36 or offset % 4 or offset + 36 > length:
                raise ValueError('invalid placeholder instruction offset')
        for key in ('spell_id', 'original_spell_id'):
            if type(row[key]) is not int or not -2 <= row[key] <= 118:
                raise ValueError('invalid placeholder spell id')
        for prefix in ('', 'original_'):
            if row[prefix+'opcode'] not in SPELL_OPS or type(row[prefix+'opcode']) is not int:
                raise ValueError('invalid placeholder opcode')
            mask = row[prefix+'difficulty_mask']
            if type(mask) is not int or not 0 < mask <= 255 or not mask & 15:
                raise ValueError('invalid placeholder difficulty mask')
        if (not isinstance(row['placeholder'], str) or not row['placeholder'].isascii() or
                not 0 < len(row['placeholder']) <= 127 or '\0' in row['placeholder']):
            raise ValueError('invalid placeholder name')
        identity = path, row['instruction_offset']
        if identity in seen:
            raise ValueError('duplicate placeholder slot')
        seen.add(identity)
        counts[path] = counts.get(path, 0) + 1
        for difficulty in range(4):
            if row['difficulty_mask'] & (1 << difficulty):
                if (not row['original_difficulty_mask'] & (1 << difficulty) or
                        effective_id(row['opcode'], row['spell_id'], difficulty) !=
                        effective_id(row['original_opcode'], row['original_spell_id'], difficulty)):
                    raise ValueError('placeholder difficulty/card identity mismatch')
    if counts != {f'data/st0{stage}.ecl': count for stage, count in ((1,5),(2,5),(3,11),(4,9),(6,18),(7,13))}:
        raise ValueError('skipgame per-stage coverage mismatch')

def derive(original, dat):
    originals = read_dat_inputs(ROOT, dat, SPELL_ECLS, original)
    pairs, source_hash = source_pairs()
    names, archives, total, unmapped = set(), [], 0, []
    for file_name, blob in originals.items():
        resource_path = 'data/' + file_name
        raw_names = [name for name in slots(blob) if name]
        unmapped.extend(dict(resource_path=resource_path, japanese=name) for name in raw_names if name not in pairs)
        hits = [name for name in raw_names if name in pairs]
        if hits:
            names.update(hits)
            total += len(hits)
            archives.append(dict(resource_path=resource_path, bytes=len(blob), sha256=digest(blob), slots=len(hits)))
    if (len(names), len(archives), total) != (60, 10, 73):
        raise ValueError(f'unexpected TH15 spell coverage: {len(names)}, {len(archives)}, {total}')
    return dict(schema='lilypatch.th15.spell-names.v1', target_id='th15_100b',
                resource_path='lilypatch/spell-names/th15_100b/ecl-spell-cards.txt', source_sha256=source_hash, game_archive_sha256=DAT_HASH,
                archives=archives, unmapped_names=unmapped,
                entries=[dict(japanese=name, chinese=pairs[name]) for name in sorted(names)])

def validate_spell_lock(document):
    exact_keys(document, 'schema target_id resource_path source_sha256 game_archive_sha256 archives unmapped_names entries', 'spell lock')
    pairs, source_hash = source_pairs()
    if (document['schema'] != 'lilypatch.th15.spell-names.v1' or document['target_id'] != 'th15_100b' or
            document['resource_path'] != 'lilypatch/spell-names/th15_100b/ecl-spell-cards.txt' or document['source_sha256'] != source_hash or
            document['game_archive_sha256'] != DAT_HASH or len(document['entries']) != 60 or len(document['archives']) != 10):
        raise ValueError('spell lock identity or coverage mismatch')
    seen = set()
    for row in document['entries']:
        exact_keys(row, 'japanese chinese', 'spell pair')
        jp, cn = row['japanese'], row['chinese']
        if jp in seen or pairs.get(jp) != cn:
            raise ValueError('duplicate or source-mismatched spell pair')
        seen.add(jp)
        original, translation = jp.encode('cp932'), cn.encode('cp936')
        if original.decode('cp932') != jp or translation.decode('cp936') != cn:
            raise ValueError('spell audit encoding roundtrip')
    seen.clear()
    import re
    for row in document['archives']:
        exact_keys(row, 'resource_path bytes sha256 slots', 'spell archive')
        if (not re.fullmatch(r'data/st0[1-7](?:bs|mbs|mbs2)\.ecl', row['resource_path']) or
                row['resource_path'] in seen or not re.fullmatch('[0-9A-F]{64}', row['sha256']) or
                type(row['bytes']) is not int or not 36 <= row['bytes'] <= 1024*1024 or
                type(row['slots']) is not int or not 0 < row['slots'] <= 119):
            raise ValueError('invalid spell archive guard')
        seen.add(row['resource_path'])
    if sum(row['slots'] for row in document['archives']) != 73:
        raise ValueError('spell slot coverage mismatch')
    if document['unmapped_names'] != [dict(resource_path='data/st01mbs.ecl', japanese='氷符「アルティメットブリザード」')]:
        raise ValueError('unmapped original-name audit changed')
    return [(r['japanese'],r['chinese']) for r in document['entries']]

def profile(document):
    validate_spell_lock(document)
    rows = document['archives']
    text = '#pragma once\n#include <array>\n#include <cstdint>\nnamespace lilypatch::th15 {\n'
    text += 'struct SpellArchiveLock { const char* path; std::uint32_t length; std::array<std::uint8_t,32> hash; };\n'
    text += f'inline constexpr std::array<SpellArchiveLock,{len(rows)}> kSpellArchives = {{{{\n'
    for row in rows:
        hash_text = sha256_byte_list(row['sha256'])
        text += f'{{"{row["resource_path"]}",{row["bytes"]},{{{hash_text}}}}},\n'
    text += '}};\n'
    skip = load_json(SKIP_LOCK)
    validate_skipgame(skip, document)
    text += 'struct SkipSpellName { const char* path; std::uint32_t offset; std::uint16_t opcode; std::int32_t id; std::uint8_t mask; const char* placeholder; const char* japanese; };\n'
    text += f'inline constexpr std::array<SkipSpellName,{len(skip["entries"])}> kSkipSpellNames = {{{{\n'
    for row in skip['entries']:
        jp = ''.join('\\x%02X' % byte for byte in row['japanese'].encode('cp932'))
        placeholder = json.dumps(row['placeholder'])
        text += f'{{"{row["resource_path"]}",{row["instruction_offset"]},{row["opcode"]},{row["spell_id"]},{row["difficulty_mask"]},{placeholder},"{jp}"}},\n'
    return text + '}};\n}\n'

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, help='original skipgame samples, or optional --derive comparison samples')
    parser.add_argument('--dat', type=Path)
    parser.add_argument('--derive', type=Path)
    parser.add_argument('--derive-skipgame', type=Path)
    parser.add_argument('--mirror', type=Path)
    parser.add_argument('--emit-profile', type=Path)
    parser.add_argument('--build', type=Path)
    args = parser.parse_args()
    if args.derive_skipgame:
        document = derive_skipgame(args.original, args.mirror, args.dat)
        args.derive_skipgame.parent.mkdir(parents=True, exist_ok=True)
        args.derive_skipgame.write_text(json.dumps(document, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    elif args.derive:
        if args.dat is None:
            parser.error('--derive requires --dat')
        document = derive(args.original, args.dat)
        args.derive.parent.mkdir(parents=True, exist_ok=True)
        args.derive.write_text(json.dumps(document, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    else:
        document = load_json(LOCK)
        validate_spell_lock(document)
        if args.emit_profile:
            args.emit_profile.write_text(profile(document), encoding='utf-8')
        elif args.build:
            dialog_guard = startup_dialog_text.guard('th15')
            import archive_text_json
            result = build(load_lock(ROOT/'content/th15/import-lock.json'), ROOT/'content/th15/source', args.build,
                           load_json(ROOT/'content/th15/image-guards/th15_100b.json'), fixed.assets('th15'),
                           [], [dialog_guard], omit_legacy_text_assets=True, minimum_launcher_version='0.1.4',
                           archive_text_resources=archive_text_json.assets('th15'))
            print(json.dumps(result))
        else:
            parser.error('select --derive, --emit-profile or --build')

if __name__ == '__main__':
    main()
