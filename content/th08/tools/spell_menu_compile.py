"""Native menu reference pairs and original profiles; no DB/ECL/runtime writes."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
from hardcoded_compile import pe_sections,raw_offset
from spell_compile import ROOT,FIELDS,decode_field,parse_spells,load_json
from atomic_file import write_atomic
from string_pair_tables import compile_pairs,format_signature
from fixed_text_json import asset_for
from cpp_profile import sha256_initializer

ROLES=('name','owner','comment1','comment2','name_format','owner_format')
NO_CARD=0xFFFFFFFF


def build_tables(exe,original,recipe):
    lock=load_json(ROOT/'game-adapters/legacy/th08/research/hardcoded-spell-lock.json')
    if (len(exe)!=lock['executable']['byte_length'] or
            hashlib.sha256(exe).hexdigest().upper()!=lock['executable']['sha256']):
        raise ValueError('menu original executable identity mismatch')
    if (not isinstance(recipe,dict) or set(recipe)!={'schema','research_only','resource','replacements','formats'} or
            recipe['schema']!='lilypatch.th08.spell-menu-pairs.v1' or recipe['research_only'] is not True or
            not isinstance(recipe['replacements'],list) or not recipe['replacements'] or
            not isinstance(recipe['formats'],dict) or set(recipe['formats'])!={'name','owner'}):
        raise ValueError('unsupported menu recipe')
    guard=next((r for r in lock['ecl_resources'] if r['file_name']==recipe['resource']),None)
    if not guard or len(original)!=guard['byte_length'] or hashlib.sha256(original).hexdigest().upper()!=guard['sha256']:
        raise ValueError('menu original ECL identity mismatch')
    sections=pe_sections(exe)
    def data(rva,length):
        at,_=raw_offset(sections,rva)
        value=exe[at:at+length]
        if len(value)!=length:raise ValueError('menu source outside original image')
        return value
    def difficulty(card):
        for index in range(5):
            pointer=struct.unpack('<I',data(0xC67D0+4*index,4))[0]
            count=struct.unpack('<I',data(0xC67E8+4*index,4))[0]
            if count>222 or pointer<0x400000:raise ValueError('menu difficulty table invalid')
            if card in struct.unpack('<'+'I'*count,data(pointer-0x400000,4*count)):return index
        return 5
    result=[];seen=set();spells={(s.sub,s.instruction):s for s in parse_spells(original)}
    def add(role,card,before,raw,text,limit,diff):
        if not isinstance(text,str) or not text.strip() or any(ord(c)<32 or ord(c)==127 for c in text):
            raise ValueError('menu text must be a nonempty single line')
        source=before.decode('cp932')
        if source.encode('cp932')!=before:raise ValueError('menu original CP932 roundtrip mismatch')
        if role<4:
            if format_signature(source):raise ValueError('menu field must be argument-free')
            text=text.replace('%','%%')
        elif format_signature(source)!=['%s']*(2 if role==4 else 3) or format_signature(text)!=format_signature(source):
            raise ValueError('menu format requires exact original string argument count')
        encoded=text.encode('cp936')
        if len(encoded)>limit or encoded.decode('cp936')!=text:raise ValueError('menu translation capacity/roundtrip')
        table,skipped=compile_pairs([[(source,text)]],maximum_bytes=64)
        if skipped:raise ValueError('empty menu pair')
        asset=f'lilypatch/th08/spell-menu/{ROLES[role]}'+(f'-{card:03}' if card!=NO_CARD else '')+'.lpts'
        result.append((dict(asset=asset,role=role,card_id=card,difficulty=diff,original_length=len(raw),
            original_sha256=hashlib.sha256(raw).hexdigest().upper()),table))
    for item in recipe['replacements']:
        if (not isinstance(item,dict) or set(item)!={'sub','instruction','card_id','field','text'} or
                any(type(item[k]) is not int for k in ('sub','instruction','card_id')) or
                not isinstance(item['field'],str) or item['field'] not in FIELDS):
            raise ValueError('invalid menu field selector')
        spell=spells.get((item['sub'],item['instruction']));key=(item['card_id'],item['field'])
        if not spell or spell.card_id!=item['card_id'] or key in seen:raise ValueError('missing/duplicate menu field')
        seen.add(key);role=ROLES.index(item['field']);before=decode_field(original,spell.offset,item['field'])
        _,capacity,_=FIELDS[item['field']]
        add(role,spell.card_id,before,before+(b'\0' if len(before)<capacity else b''),item['text'],capacity-1,difficulty(spell.card_id))
    for role,rva in [(4,0xB9448),(5,0xB942C)]:
        before=data(rva,64).split(b'\0',1)[0]
        if len(before)==64:raise ValueError('menu format has no bounded terminator')
        add(role,NO_CARD,before,before+b'\0',recipe['formats'][ROLES[role].split('_')[0]],63,NO_CARD)
    return result


def profile_source(pairs):
    rows=[]
    for entry,table in pairs:
        rows.append('    {'+f'"{asset_for(entry,"spells")}",{entry["card_id"]},{entry["role"]},{entry["difficulty"]},'+
            f'{entry["original_length"]},'+sha256_initializer(entry['original_sha256'].upper())+'}')
    return ('// Generated menu metadata; no original bytes or executable code.\n#pragma once\n'
        '#include "spell_menu_sources.hpp"\nnamespace lilypatch::th08 {\n'+
        f'constexpr std::array<SpellMenuProfile,{len(rows)}> kSpellMenuProfiles{{{{\n'+
        ',\n'.join(rows)+'\n}};\n}\n')


def build(args):
    exe,original,recipe,work,profile=[getattr(args,k).resolve() for k in ('exe','original','recipe','work','profile')]
    root=(ROOT/'build/th08').resolve()
    if any(not p.is_relative_to(root) for p in (exe,original,work,profile)):
        raise ValueError('menu input/output must stay under build/th08')
    pairs=build_tables(exe.read_bytes(),original.read_bytes(),load_json(recipe))
    outputs=[work/(Path(e['asset']).name) for e,_ in pairs]+[profile]
    if (len(set(outputs+[work]))!=len(outputs)+1 or any(p in outputs or p==work for p in (exe,original,recipe))):
        raise ValueError('menu input/output alias')
    for (_,table),path in zip(pairs,outputs):write_atomic(path,table)
    write_atomic(profile,profile_source(pairs).encode('utf-8'))
    print(f'TH08 guarded menu tables: {len(pairs)}; no DB/ECL/runtime write.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('exe','original','recipe','work','profile'):parser.add_argument('--'+name,type=Path,required=True)
    build(parser.parse_args())
