"""Native reference pairs and original literal profiles; no delivery DB writes."""
import argparse
from functools import cache
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'content/tools'))
from content_source import load_json
from cpp_profile import sha256_initializer
from atomic_file import write_atomic
from string_pair_tables import compile_pairs, format_signature
from pe32 import pe_file_sections as pe_sections, rva_file_span as raw_offset
from translation_source import verify_inherited_strings
from fixed_text_json import asset_for


def build_tables(exe, recipe):
    tables, = build_table_groups(exe, (recipe,))
    return tables


def build_table_groups(exe, recipes, *, inherited_snapshot=None):
    """Build recipe groups from one verified executable and inherited source."""
    lock = load_json(ROOT / 'game-adapters/legacy/th08/research/hardcoded-text-lock.json')
    if (len(exe) != lock['executable']['byte_length'] or
            hashlib.sha256(exe).hexdigest().upper() != lock['executable']['sha256']):
        raise ValueError('TH08 hardcoded original executable identity mismatch')
    sections = pe_sections(exe)
    entries = {entry['id']: entry for entry in lock['entries']}

    @cache
    def inherited_strings():
        if inherited_snapshot is None:
            return verify_inherited_strings()
        return inherited_snapshot.strings

    return [_build_recipe_tables(exe, recipe, sections, entries, inherited_strings) for recipe in recipes]


def _build_recipe_tables(exe, recipe, sections, entries, inherited_strings):
    if (not isinstance(recipe, dict) or set(recipe) != {'schema', 'research_only', 'replacements'} or
            recipe['schema'] != 'lilypatch.th08.hardcoded-replacements.v1' or recipe['research_only'] is not True or
            not isinstance(recipe['replacements'], list) or not recipe['replacements']):
        raise ValueError('unsupported TH08 hardcoded recipe')
    result, seen = [], set()
    for item in recipe['replacements']:
        if (not isinstance(item, dict) or set(item) not in ({'id', 'text'}, {'id', 'source_id'}, {'id','identity_format'}) or
                not isinstance(item['id'], str)):
            raise ValueError('unsupported hardcoded selector')
        entry = entries.get(item['id'])
        if not entry or item['id'] in seen:
            raise ValueError('unknown or duplicate hardcoded selector')
        seen.add(item['id'])
        at, _ = raw_offset(sections, int(entry['rva'], 16))
        original = exe[at:at + entry['original_length']]
        if (not original.endswith(b'\0') or b'\0' in original[:-1] or
                hashlib.sha256(original).hexdigest().upper() != entry['original_sha256']):
            raise ValueError('TH08 hardcoded original literal guard mismatch')
        before = original[:-1].decode('cp932')
        extended='route' in entry
        if before.encode('cp932') != original[:-1] or (not extended and format_signature(before)):
            raise ValueError('only verified argument-free TH08 literals are admitted')
        calls=entry.get('calls',[dict(rva=entry['call_rva'],cleanup_hex='83C414')])
        target_rva={0:0x663B0,1:0x66650,2:0x3EA00,4:0x3EB60,5:0x664A0}.get(entry.get('route',0))
        for caller in calls:
            call=int(caller['rva'],16);code_at,_=raw_offset(sections,call)
            cleanup=bytes.fromhex(caller['cleanup_hex']);code=exe[code_at:code_at+5+len(cleanup)]
            target=call+5+int.from_bytes(code[1:5],'little',signed=True)
            if code[0]!=0xE8 or target!=target_rva or code[5:]!=cleanup:
                raise ValueError('TH08 hardcoded formatter call/cleanup mismatch')
        if entry.get('direct_center_call'):
            call=int(entry['direct_center_call'],16);at,_=raw_offset(sections,call);code=exe[at:at+8]
            if code[0]!=0xE8 or call+5+int.from_bytes(code[1:5],'little',signed=True)!=0x66650 or code[5:]!=b'\x83\xc4\x14':
                raise ValueError('TH08 character centered call mismatch')
        if 'translation_id' in entry or 'source_id' in item:
            if item.get('source_id') != entry.get('translation_id',entry['reference_id']):
                raise ValueError('TH08 inherited literal requires its locked translation ID')
            text = inherited_strings()[item['source_id']]
            if entry['id'] == 'th08-stats-play-count':
                # The inherited entry supplies only the translated label.
                # Keep the original English column headings and their spacing.
                label, suffix = before[:5], before[5:]
                if label != 'プレイ回数':
                    raise ValueError('unexpected TH08 statistics header')
                text = text.ljust(len(label), '\u3000') + suffix
        elif entry.get('identity_format') is True and item.get('identity_format') is True:
            text=before
        else:
            if 'text' not in item:
                raise ValueError('owned literal requires explicit text')
            text = item['text']
        if not isinstance(text, str) or not text or any((ord(c) < 32 and not (entry.get('route') in (2,4) and c in '\r\n')) or ord(c) == 127 for c in text):
            raise ValueError('TH08 hardcoded text must be a nonempty single line')
        if extended:
            import re
            signature=format_signature(before)
            if signature!=format_signature(text) or any(not re.fullmatch(r'%[-+ #0]*[0-9]*(?:\.[0-9]+)?[ds]',t) for t in signature):
                raise ValueError('unsupported or changed TH08 format arguments')
        try:
            table, skipped = compile_pairs([[(before, text if extended else text.replace('%', '%%'))]],
                                          maximum_bytes=max(entry.get('maximum',63),entry['original_length']-1),
                                          preserve_whitespace=bool(entry.get('copy_after')) or extended)
            if len((text if extended else text.replace('%','%%')).encode('cp936'))>entry.get('maximum',63):
                raise ValueError('TH08 hardcoded translated pattern capacity')
        except UnicodeEncodeError as error:
            raise ValueError('TH08 hardcoded text is not CP936') from error
        if skipped:
            raise ValueError('TH08 hardcoded translation must not be blank')
        result.append((entry, table))
    return result


def profile_source(tables):
    def callers(entry):
        values=[]
        for c in entry.get('calls',[]):
            code=bytes.fromhex(c['cleanup_hex'])
            values.append('{'+str(int(c['rva'],16)+5)+','+str(len(code))+','+hex(int.from_bytes(code,'little'))+'}')
        return '{{'+','.join(values)+'}}'
    rows = []
    for entry, table in tables:
        rows.append('    {' + f'"{asset_for(entry,"hardcoded")}",{entry["rva"]},{entry["original_length"]},' +
                    sha256_initializer(entry['original_sha256'].upper()) + ',' + str(0 if entry.get('route')==3 else int(entry['call_rva'], 16) + 5) + ',' +
                    entry.get('copy_after','0') + ','+str(entry.get('route',0))+','+str(entry.get('maximum',63))+','+callers(entry)+','+str(int(entry['direct_center_call'],16)+5 if entry.get('direct_center_call') else 0)+'}')
    return ('// Generated literal/entry provenance only. No original text or executable code.\n#pragma once\n'
            '#include "hardcoded_text_sources.hpp"\nnamespace lilypatch::th08 {\n'
            f'constexpr std::array<HardcodedTextProfile,{len(rows)}> kHardcodedProfiles{{{{\n' +
            ',\n'.join(rows) + '\n}};\n}\n')


def build(args):
    exe_path, recipe_path = args.exe.resolve(), args.recipe.resolve()
    work, profile, report = args.work.resolve(), args.profile.resolve(), args.report.resolve()
    root = (ROOT / 'build/th08').resolve()
    if any(not p.is_relative_to(root) for p in (work, profile, report)):
        raise ValueError('hardcoded outputs must stay under build/th08')
    tables = build_tables(exe_path.read_bytes(), load_json(recipe_path))
    outputs = [work / (entry['id'] + '.lpts') for entry, _ in tables] + [profile, report]
    if (len(set(outputs + [work])) != len(outputs) + 1 or exe_path in outputs or recipe_path in outputs):
        raise ValueError('hardcoded inputs/outputs must not alias')
    metadata = dict(research_only=True, runtime_support=False, entries=[dict(
        id=entry['id'], asset=entry['asset'], byte_length=len(table),
        sha256=hashlib.sha256(table).hexdigest().upper()) for entry, table in tables])
    header = profile_source(tables).encode('utf-8')
    for (entry, table), path in zip(tables, outputs):
        write_atomic(path, table)
    write_atomic(profile, header)
    write_atomic(report, (json.dumps(metadata, indent=2) + '\n').encode('utf-8'))
    print(f'TH08 hardcoded tables compiled: {len(tables)} guarded literals; no DB/runtime change.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('exe', 'recipe', 'work', 'profile', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    build(parser.parse_args())
