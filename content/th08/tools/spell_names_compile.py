"""Compile drawing-only TH08 spell name pairs. Never rewrite an ECL or a DB."""
import argparse
import hashlib
from pathlib import Path
from spell_compile import ROOT, decode_field, parse_spells, load_json
from atomic_file import write_atomic
from string_pair_tables import compile_pairs, format_signature
from fixed_text_json import asset_for
from cpp_profile import sha256_initializer


def build_pairs(original, recipe):
    lock=load_json(ROOT/'game-adapters/legacy/th08/research/hardcoded-spell-lock.json')
    if (not isinstance(recipe,dict) or set(recipe)!={'schema','research_only','resource','replacements'} or
            recipe['schema']!='lilypatch.th08.spell-name-pairs.v1' or recipe['research_only'] is not True or
            not isinstance(recipe['replacements'],list) or not recipe['replacements']):
        raise ValueError('unsupported drawing-only spell name recipe')
    guard=next((r for r in lock['ecl_resources'] if r['file_name']==recipe['resource']),None)
    if not guard or len(original)!=guard['byte_length'] or hashlib.sha256(original).hexdigest().upper()!=guard['sha256']:
        raise ValueError('spell name source identity mismatch')
    spells={(s.sub,s.instruction):s for s in parse_spells(original)}
    result=[];seen=set()
    for item in recipe['replacements']:
        if (not isinstance(item,dict) or set(item)!={'sub','instruction','card_id','text'} or
                any(type(item[k]) is not int for k in ('sub','instruction','card_id'))):
            raise ValueError('invalid spell name selector')
        spell=spells.get((item['sub'],item['instruction']))
        if not spell or spell.card_id!=item['card_id'] or spell.card_id in seen:
            raise ValueError('missing or duplicate spell name/card ID')
        before=decode_field(original,spell.offset,'name'); source=before.decode('cp932')
        if before!=source.encode('cp932') or format_signature(source):
            raise ValueError('spell name original must be argument-free CP932')
        text=item['text']
        if not isinstance(text,str) or not text.strip() or any(ord(c)<32 or ord(c)==127 for c in text):
            raise ValueError('spell name must be a nonempty single line')
        try:
            table,skipped=compile_pairs([[(source,text.replace('%','%%'))]],maximum_bytes=47)
        except UnicodeEncodeError as error:
            raise ValueError('spell name must be CP936') from error
        if skipped: raise ValueError('empty spell name pair')
        result.append((dict(card_id=spell.card_id,asset=f'lilypatch/th08/spell/name-{spell.card_id:03}.lpts',
            original_length=len(before)+1,original_sha256=hashlib.sha256(before+b'\0').hexdigest().upper(),
            encoded_offset=spell.offset+20),table))
        seen.add(spell.card_id)
    return result


def profile_source(pairs):
    rows=[f'    {{"{asset_for(e,"spells")}",{e["card_id"]},{e["original_length"]},'+sha256_initializer(e['original_sha256'].upper())+'}' for e,t in pairs]
    return ('// Generated drawing-only spell metadata; no ECL code or original text.\n#pragma once\n'
            '#include "spell_name_sources.hpp"\nnamespace lilypatch::th08 {\n'+
            f'constexpr std::array<SpellNameProfile,{len(rows)}> kSpellNameProfiles{{{{\n'+
            ',\n'.join(rows)+'\n}};\n}\n')


def build(args):
    original,recipe,work,profile=[getattr(args,k).resolve() for k in ('original','recipe','work','profile')]
    root=(ROOT/'build/th08').resolve()
    if any(not p.is_relative_to(root) for p in (original,work,profile)):
        raise ValueError('spell name input/output must stay under build/th08')
    pairs=build_pairs(original.read_bytes(),load_json(recipe))
    outputs=[work/f'name-{entry["card_id"]:03}.lpts' for entry,_ in pairs]+[profile]
    if (len(set(outputs+[work]))!=len(outputs)+1 or any(p in outputs for p in (original,recipe)) or
            work in (original,recipe)):
        raise ValueError('spell name input/output alias')
    header=profile_source(pairs).encode('utf-8')
    for (_,table),path in zip(pairs,outputs):write_atomic(path,table)
    write_atomic(profile,header)
    print(f'TH08 drawing-only spell tables: {len(pairs)}; no ECL/DB/runtime write.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('original','recipe','work','profile'):parser.add_argument('--'+name,type=Path,required=True)
    build(parser.parse_args())
