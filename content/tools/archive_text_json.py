"""TH14/TH15 readable archive text; normal builds deliver the UTF-8 source verbatim."""
import argparse
import json
from pathlib import Path
import re
import tempfile
from text_json_pairs import load, encode
from content_source import digest as sha
from cpp_profile import sha256_byte_list
from atomic_file import publish_staged_import, write_atomic
from json_objects import TEXT_V1_SCHEMA, is_unicode_literal, text_v1_entries
from locked_file import read_locked_asset, read_locked_file
from msg_records import iter_msg_records, read_flagged_msg_entries
from rolling_xor import xor_rolling as crypt
from verified_dat import extract_verified_dat

ROOT = Path(__file__).resolve().parents[2]
ORDER = {'th14': (1,2,3,4,5,6,7,9,10,11,12,14,15,18,19,16,17),
         'th15': (1,2,4,3,5,6,7,8,9,10,11,12,13,16,17,14,15)}
ARCHIVE_TEXT_PATH = re.compile(r'data/(?:st0[1-7][a-f]|e[0-1][0-9])\.msg|data/musiccmt\.txt')

def folder(game):
    if game not in ORDER:
        raise ValueError('unsupported archive text target')
    return ROOT/'content'/game/'text-json'

def msg(raw, ending):
    if not 12 <= len(raw) <= 64*1024*1024:
        raise ValueError('MSG size')
    header, entries = read_flagged_msg_entries(raw)
    offsets = {offset for offset,_ in entries}
    records = []
    for at,time,opcode,size in iter_msg_records(raw, header):
        value = raw[at+4:at+4+size]
        if opcode == (3 if ending else 17):
            decoded = crypt(value)
            if b'\0' not in decoded:
                raise ValueError('MSG NUL')
            value = decoded.split(b'\0')[0]
        records.append((at,time,opcode,value))
    if not offsets <= {r[0] for r in records}:
        raise ValueError('MSG entry boundary')
    groups, at = [], 0
    while at < len(records):
        if records[at][2] != (3 if ending else 17):
            groups.append(('control',records[at:at+1])); at += 1
        else:
            end = at+1
            while end<len(records) and records[end][2]==records[at][2] and records[end][0] not in offsets:
                end += 1
            groups.append(('text',records[at:end])); at=end
    return entries,groups

def music(raw, game, page):
    lines = [v for v in raw.decode(page).splitlines() if v]
    result, at = [], 0
    while at<len(lines):
        if lines[at].startswith('#') or not lines[at].strip(' '):
            at += 1; continue
        n=len(result)
        if n>=17 or at+10>len(lines) or lines[at]!=f'@bgm/{game}_{ORDER[game][n]:02}':
            raise ValueError('music order/coverage')
        result.append((lines[at][1:],lines[at+1:at+10])); at+=10
    if len(result)!=17:
        raise ValueError('music coverage')
    return result

def validate(game, path, raw, rows):
    doc = load(raw)
    entries = text_v1_entries(doc, game + '_100b', path)
    if entries is None or set(entries) != {row['id'] for row in rows}:
        raise ValueError('archive text document identity/coverage')
    is_music=path=='data/musiccmt.txt'
    is_ending=Path(path).name.startswith('e')
    for row in rows:
        entry=entries[row['id']]
        if (set(entry)!={'original_lines','translated_lines'} or entry['original_lines']!=row['original_lines'] or
                not isinstance(entry['translated_lines'],list) or
                not 1<=len(entry['translated_lines'])<=len(row['original_lines']) or
                (is_music and len(entry['translated_lines'])!=9)):
            raise ValueError('archive text row/original/line count')
        for original, text in zip(row['original_lines'],entry['translated_lines']):
            if not is_unicode_literal(text, 4096):
                raise ValueError('archive Unicode literal')
            if is_music:
                if text.startswith(('@','#')):
                    raise ValueError('music Unicode literal')
                continue
            if '%' in text:
                raise ValueError('archive text controls/format')
            # Endings retain the native line as their formatter carrier.
            if is_ending:
                carrier=original.encode('cp932')
                if not 1<=len(carrier)<=131 or b'%' in carrier:
                    raise ValueError('ending native carrier')
                continue
            prefix=0
            if text.startswith('|'):
                match=re.match(r'[|]([+-]?[0-9]+),([+-]?[0-9]+),',text)
                # The renderer doubles both parameters. Match the runtime's signed bound.
                if not match or any(not -1073741823<=int(v)<=1073741823 for v in match.groups()):
                    raise ValueError('MSG ruby declaration')
                prefix=match.end()
            # Native stage buffers hold 131 carrier bytes plus NUL. Count
            # non-ASCII scalars as two cells, including supplementary characters.
            if prefix+sum(1 if ord(c)<0x80 else 2 for c in text[prefix:])>131:
                raise ValueError('stage MSG carrier capacity')
    return doc

def documents(game, refresh=False):
    return _documents(game, folder(game), refresh)

def _documents(game, base, refresh=False):
    if base.is_symlink() or (base/'source-manifest.json').is_symlink():
        raise ValueError('source links rejected')
    lock=load((base/'source-manifest.json').read_bytes())
    if (set(lock)!={'schema','game_id','target_id','game_archive_sha256','documents','control_fixes'} or
            lock['schema']!='lilypatch.archive-text-source.v1' or lock['game_id']!=game or lock['target_id']!=game+'_100b'):
        raise ValueError('archive text source lock')
    native_source = ROOT / 'content' / game / 'source'
    native = json.loads((native_source / 'source-manifest.json').read_text('utf-8'))
    imported={r['resource_path']:r for r in native['resources'] if r['resource_path'].endswith('.msg') or r['resource_path']=='data/musiccmt.txt'}
    if set(imported)!=set(lock['documents']) or len(imported)!=(55 if game=='th14' else 37):
        raise ValueError('archive text import coverage')
    image=json.loads((ROOT/f'content/{game}/image-guards/{game}_100b.json').read_text('utf-8'))
    if lock['game_archive_sha256']!=image['game_archive_sha256']:
        raise ValueError('archive text DAT binding')
    expected_fixes=[] if game=='th14' else [dict(resource='data/st02a.msg',record=72,time=0,opcode=13,original=7,translation=5)]
    if lock['control_fixes']!=expected_fixes:
        raise ValueError('adapter-owned control exception changed')
    output={}
    for path,row in lock['documents'].items():
        if (not ARCHIVE_TEXT_PATH.fullmatch(path) or
                set(row)!={'sha256','byte_length','imported_sha256','original_sha256','original_bytes','rows'} or
                imported[path]['sha256']!=row['imported_sha256'] or
                not re.fullmatch('[0-9A-F]{64}',row['original_sha256']) or not 0<row['original_bytes']<=64*1024*1024):
            raise ValueError('archive text original/import binding')
        try:
            read_locked_file(native_source / path, imported[path]['bytes'], row['imported_sha256'], uppercase=True)
        except ValueError as error:
            raise ValueError('archive text original/import binding') from error
        source=base/(Path(path).name+'.json')
        if source.is_symlink() or base.is_symlink():
            raise ValueError('source link')
        if refresh:
            raw = source.read_bytes()
        else:
            try:
                raw = read_locked_asset(source, row)
            except ValueError as error:
                raise ValueError('archive text source digest; use --refresh-lock after editing') from error
        validate(game,path,raw,row['rows'])
        if refresh:
            row.update(sha256=sha(raw),byte_length=len(raw))
        output[path]=raw
    if {p.name for p in base.iterdir()}!={Path(p).name+'.json' for p in imported}|{'source-manifest.json'}:
        raise ValueError('unexpected archive text source file')
    if refresh:
        write_atomic(base/'source-manifest.json',encode(lock))
    return lock,output

def assets(game):
    lock,docs=documents(game)
    return [(dict(resource_path=path+'.json',source_encoding='UTF-8',sha256=lock['documents'][path]['sha256'],
                  imported_resource_path=path,imported_sha256=lock['documents'][path]['imported_sha256'],
                  original_sha256=lock['documents'][path]['original_sha256'],original_bytes=lock['documents'][path]['original_bytes']),raw)
            for path,raw in docs.items()]

def profile(game):
    lock,_=documents(game)
    text='#pragma once\n#include <array>\n#include "archive_text_json.hpp"\n'
    text+=f'namespace lilypatch::{game} {{\ninline constexpr std::array<new_engine::ArchiveTextGuard,{len(lock["documents"])}> kArchiveTextGuards={{{{\n'
    for path,row in lock['documents'].items():
        digest=sha256_byte_list(row['original_sha256'])
        text+=f'{{"{path}",{row["original_bytes"]},{{{digest}}}}},\n'
    text+='}};\n'
    fixes=lock['control_fixes']
    text+=f'inline constexpr std::array<new_engine::MsgControlFix,{len(fixes)}> kArchiveTextFixes={{{{\n'
    for fix in fixes:
        text+='{'+json.dumps(fix['resource'])+','+','.join(str(fix[k]) for k in ('record','time','opcode','original','translation'))+'},\n'
    text+='}};\n'
    text+='inline constexpr std::array<int,17> kArchiveMusicOrder={'+','.join(map(str,ORDER[game]))+'};\n'
    return text+'}\n'

def bootstrap(game, original, dat):
    base=folder(game)
    if base.exists() or base.is_symlink():
        raise ValueError('bootstrap requires absent archive text source')
    images=json.loads((ROOT/f'content/{game}/image-guards/{game}_100b.json').read_text('utf-8'))
    source=ROOT/f'content/{game}/source'
    manifest=json.loads((source/'source-manifest.json').read_text('utf-8'))
    items = [item for item in manifest['resources']
             if item['resource_path'].endswith('.msg') or item['resource_path'] == 'data/musiccmt.txt']
    if any(not ARCHIVE_TEXT_PATH.fullmatch(item['resource_path']) for item in items):
        raise ValueError('unsupported archive text path')
    names = [Path(item['resource_path']).name for item in items]
    lock=dict(schema='lilypatch.archive-text-source.v1',game_id=game,target_id=game+'_100b',
              game_archive_sha256=images['game_archive_sha256'],documents={},control_fixes=[])
    with extract_verified_dat(ROOT, game, dat, lock['game_archive_sha256'], names) as (_, extracted):
        originals = {name: (extracted / name).read_bytes() for name in names}
    outputs={}
    for item, name in zip(items, names):
        path = item['resource_path']
        before = originals[name]
        if original is not None and before != (original / name).read_bytes():
            raise ValueError(f'original text sample differs from pinned DAT: {name}')
        try:
            after = read_locked_file(source / path, item['bytes'], item['sha256'], uppercase=True)
        except ValueError as error:
            raise ValueError(f'imported translation snapshot changed: {path}') from error
        entries={}
        if path.endswith('.msg'):
            a,x=msg(before,Path(path).name.startswith('e'));b,y=msg(after,Path(path).name.startswith('e'))
            if len(x)!=len(y) or [v for _,v in a]!=[v for _,v in b]: raise ValueError('MSG structure differs')
            ordinal=0
            for (kind,records),(kind2,translated) in zip(x,y):
                if kind!=kind2: raise ValueError('MSG group mismatch')
                if kind=='control':
                    _,t,op,v=records[0];_,u,op2,w=translated[0]
                    if (t,op,v)!=(u,op2,w):
                        fix=dict(resource=path,record=ordinal,time=t,opcode=op,original=int.from_bytes(v,'little'),translation=int.from_bytes(w,'little'))
                        if game!='th15' or fix!=dict(resource='data/st02a.msg',record=72,time=0,opcode=13,original=7,translation=5): raise ValueError('unaudited non-text change')
                        lock['control_fixes'].append(fix)
                else:
                    if len(translated)>len(records) or [r[1] for r in records[:len(translated)]]!=[r[1] for r in translated]: raise ValueError('MSG timing changed')
                    key=f'text-{len(entries):03}'
                    entries[key]=dict(original_lines=[r[3].decode('cp932') for r in records],translated_lines=[r[3].decode('cp936') for r in translated])
                ordinal+=len(records)
        else:
            # Carry forward the independently approved TH15 music edit once.
            if game=='th15':
                old='、能让人们被噩梦折磨，'.encode('cp936')
                if after.count(old)!=1: raise ValueError('approved music revision identity changed')
                after=after.replace(old,'、让人们被噩梦折磨，'.encode('cp936'))
            a=music(before,game,'cp932');b=music(after,game,'cp936')
            for (key,jp),(key2,cn) in zip(a,b):
                if key!=key2: raise ValueError('music path mismatch')
                entries[key.replace('/','-')]=dict(original_lines=jp,translated_lines=cn)
        raw=encode(dict(schema=TEXT_V1_SCHEMA,target_id=game+'_100b',resource=path,entries=entries))
        rows=[dict(id=key,original_lines=value['original_lines']) for key,value in entries.items()]
        validate(game,path,raw,rows)
        lock['documents'][path]=dict(sha256=sha(raw),byte_length=len(raw),imported_sha256=item['sha256'],
                                    original_sha256=sha(before),original_bytes=len(before),rows=rows)
        outputs[Path(path).name+'.json']=raw
    with tempfile.TemporaryDirectory(prefix='.archive-text-', dir=base.parent) as temporary:
        pending = Path(temporary) / base.name
        for name, raw in outputs.items():
            write_atomic(pending / name, raw)
        write_atomic(pending / 'source-manifest.json', encode(lock))
        _documents(game, pending)
        publish_staged_import(pending, base)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game',required=True,choices=tuple(ORDER))
    modes=parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--bootstrap',action='store_true');modes.add_argument('--refresh-lock',action='store_true')
    modes.add_argument('--emit-profile',type=Path);modes.add_argument('--export',type=Path)
    parser.add_argument('--original', type=Path, help='optional comparison with original DAT extraction')
    parser.add_argument('--dat', type=Path)
    args=parser.parse_args()
    if args.bootstrap:
        if args.dat is None:
            parser.error('--bootstrap requires --dat')
        bootstrap(args.game, args.original, args.dat)
    elif args.refresh_lock: documents(args.game,True)
    elif args.emit_profile: write_atomic(args.emit_profile,profile(args.game).encode('utf-8'))
    else:
        report=[]
        for item,raw in assets(args.game):
            path=args.export/Path(item['resource_path']).name
            write_atomic(path,raw);report.append(dict(item,file=str(path)))
        print(json.dumps(report))
