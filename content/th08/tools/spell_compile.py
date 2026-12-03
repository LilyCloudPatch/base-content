"""TH08-only sparse ECL-122 text compiler; no DB or runtime authorization."""
import argparse
from dataclasses import dataclass
import hashlib
import importlib.util
from functools import cache
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'content/tools'))
from content_source import load_json
from atomic_file import write_atomic
from locked_file import read_locked_asset

@cache
def native_layout():
    spec = importlib.util.spec_from_file_location(
        'th08_skipgame_layout', ROOT / 'content/th08/packages/thpatch-skipgame/build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Offsets include the twelve-byte ECL instruction header. Each capacity includes NUL.
FIELDS = {'name': (20, 48, 0xAA), 'owner': (68, 48, 0xBB),
          'comment1': (116, 64, 0xDD), 'comment2': (180, 64, 0xEE)}


@dataclass(frozen=True)
class Spell:
    sub: int
    instruction: int
    offset: int
    card_id: int


def parse_spells(data):
    subs, _ = native_layout().validate_ecl(data)
    starts = struct.unpack_from('<' + 'I' * subs, data, 72)
    result = []
    for sub, begin in enumerate(starts):
        end = starts[sub + 1] if sub + 1 < subs else struct.unpack_from('<I', data, 8)[0]
        at, instruction = begin, 0
        while struct.unpack_from('<I', data, at)[0] != 0xFFFFFFFF:
            opcode, size = struct.unpack_from('<HH', data, at + 4)
            if opcode == 122:
                if size != 244 or at + size > end:
                    raise ValueError('TH08 spell instruction must be exactly 244 bytes')
                card_id = struct.unpack_from('<H', data, at + 14)[0]
                if card_id >= 222:
                    raise ValueError('TH08 spell ID outside original record array')
                for field in FIELDS:
                    decode_field(data, at, field)
                result.append(Spell(sub, instruction, at, card_id))
            at += size
            instruction += 1
    return tuple(result)


def decode_field(data, instruction_offset, field):
    relative, capacity, key = FIELDS[field]
    at = instruction_offset + relative
    raw = bytes(value ^ key for value in data[at:at + capacity])
    if len(raw) != capacity:
        raise ValueError('unterminated TH08 spell field')
    # Original descriptions can fill all 64 bytes. Their UI copies into a
    # separately zeroed 128-byte local area. New text still reserves its NUL.
    if b'\0' not in raw:
        if capacity == 64:
            return raw
        raise ValueError('unterminated TH08 spell name/owner')
    end = raw.index(0)
    if any(raw[end:]):
        raise ValueError('TH08 spell field has nonzero padding')
    return raw[:end]


def compile_spells(original, replacements):
    spells = {(s.sub, s.instruction): s for s in parse_spells(original)}
    if not isinstance(replacements, list):
        raise ValueError('TH08 spell replacements must be a list')
    candidate, selected = bytearray(original), set()
    for item in replacements:
        if not isinstance(item, dict) or set(item) != {'sub', 'instruction', 'card_id', 'field', 'text'}:
            raise ValueError('unsupported TH08 spell selector')
        if any(type(item[k]) is not int for k in ('sub', 'instruction', 'card_id')):
            raise ValueError('TH08 spell selector must use integer indices')
        spell = spells.get((item['sub'], item['instruction']))
        field, text = item['field'], item['text']
        if (not spell or spell.card_id != item['card_id'] or not isinstance(field, str) or field not in FIELDS or
                (spell.offset, field) in selected):
            raise ValueError('missing, mismatching or duplicate TH08 spell selector')
        if not isinstance(text, str) or not text or any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise ValueError('TH08 spell text must be a nonempty single line')
        escaped = text.replace('%', '%%')
        try:
            encoded = escaped.encode('cp936', errors='strict')
        except UnicodeEncodeError as error:
            raise ValueError('TH08 spell text is not CP936') from error
        relative, capacity, key = FIELDS[field]
        if encoded.decode('cp936', errors='strict') != escaped or len(encoded) >= capacity:
            raise ValueError('TH08 spell text exceeds fixed field capacity')
        raw = encoded + bytes(capacity - len(encoded))
        at = spell.offset + relative
        candidate[at:at + capacity] = bytes(value ^ key for value in raw)
        selected.add((spell.offset, field))
    result = bytes(candidate)
    if len(result) != len(original) or parse_spells(result) != tuple(spells.values()):
        raise ValueError('TH08 spell structure changed')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('recipe', 'original', 'output', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    paths = [p.resolve() for p in (args.original, args.output, args.report)]
    build = (ROOT / 'build/th08').resolve()
    if (any(not p.is_relative_to(build) for p in paths) or len(set(paths)) != 3 or
            args.recipe.resolve() in paths[1:]):
        raise ValueError('TH08 spell input/outputs must be distinct files under build/th08')
    recipe = load_json(args.recipe)
    if (not isinstance(recipe, dict) or set(recipe) != {'schema', 'research_only', 'resource', 'replacements'} or
            recipe['schema'] != 'lilypatch.th08.spell-replacements.v1' or recipe['research_only'] is not True):
        raise ValueError('unsupported TH08 spell recipe')
    lock = load_json(ROOT / 'game-adapters/legacy/th08/research/hardcoded-spell-lock.json')
    guard = next((r for r in lock['ecl_resources'] if r['file_name'] == recipe['resource']), None)
    if not guard:
        raise ValueError('TH08 spell resource is not locked')
    original = read_locked_asset(args.original, guard)
    for spell in parse_spells(original):
        for field in FIELDS:
            raw = decode_field(original, spell.offset, field)
            if raw.decode('cp932').encode('cp932') != raw:
                raise ValueError('TH08 spell original CP932 roundtrip mismatch')
    candidate = compile_spells(original, recipe['replacements'])
    report = dict(research_only=True, runtime_support=False, resource=recipe['resource'],
                  byte_length=len(candidate), original_sha256=guard['sha256'],
                  candidate_sha256=hashlib.sha256(candidate).hexdigest().upper(),
                  replacement_count=len(recipe['replacements']), offsets_unchanged=True)
    write_atomic(args.output, candidate)
    write_atomic(args.report, (json.dumps(report, indent=2) + '\n').encode('utf-8'))
    print('TH08 spell text compiled; no DB or runtime change.')


if __name__ == '__main__':
    main()
