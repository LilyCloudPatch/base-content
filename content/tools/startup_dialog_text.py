"""Adapter-owned startup layout; all editable captions live in hardcoded.json."""
import argparse
import copy
import json
from pathlib import Path
from text_json_pairs import ROOT, asset, documents, pairs
from win32_dialogs import compile_dialog
from cpp_profile import sha256_byte_list

IDS = ('startup-dialog-title','startup-dialog-resolution-label','startup-dialog-resolution-640',
       'startup-dialog-resolution-960','startup-dialog-resolution-1280','startup-dialog-fullscreen',
       'startup-dialog-ask','startup-dialog-start')

def layout(game):
    doc=json.loads((ROOT/f'content/{game}/startup-dialogs/{game}_100b.json').read_text('utf-8'))
    if (set(doc)!={'schema','target_id','source','dialog'} or doc['schema']!='lilypatch.startup-dialog-layout.v1' or
            doc['target_id']!=game+'_100b' or doc['dialog']['title_key']!=IDS[0] or
            tuple(c['title_key'] for c in doc['dialog']['controls'])!=IDS[1:]):
        raise ValueError('startup layout identity/fields')
    source=doc['source']
    if (set(source)!={'resource_type','resource_id','language_id','original_bytes','original_sha256'} or
            (source['resource_type'],source['resource_id'],source['language_id'],source['original_bytes'])!=(5,203,1041,438) or
            len(source['original_sha256'])!=64 or len(bytes.fromhex(source['original_sha256']))!=32):
        raise ValueError('startup original resource guard')
    expected=[65535 if game=='th14' else 4294967295,205,206,207,203,202,208]
    if [c['id'] for c in doc['dialog']['controls']]!=expected:
        raise ValueError('startup control identity/order')
    lock,_=documents(game)
    rows=lock['documents']['hardcoded']['profiles']
    if {p['id'] for p in rows if p['id'].startswith('startup-dialog-')}!=set(IDS):
        raise ValueError('startup text coverage')
    compile_dialog(materialize(doc,{key:'_' for key in IDS}))
    return doc

def materialize(doc,texts):
    dialog=copy.deepcopy(doc['dialog'])
    dialog['title']=texts[dialog.pop('title_key')]
    for control in dialog['controls']:
        control['title']=texts[control.pop('title_key')]
    return dialog

def translated_template(game):
    doc=layout(game);lock,_=documents(game)
    translations=pairs(game,'hardcoded')
    texts={row['id']:cn for row,(_,cn) in zip(lock['documents']['hardcoded']['profiles'],translations)}
    return compile_dialog(materialize(doc,texts))

def guard(game):
    source=layout(game)['source']
    return dict(resource_path=asset(game,'hardcoded'),original_sha256=source['original_sha256'],original_bytes=source['original_bytes'])

def profile(game):
    doc=layout(game)
    # The skeleton has no translated captions. Runtime rebuilds every UTF-16 string.
    skeleton=compile_dialog(materialize(doc,{key:'_' for key in IDS}))
    digest=sha256_byte_list(doc['source']['original_sha256'])
    text='#pragma once\n#include <array>\n#include "startup_dialog_json.hpp"\n'
    text+=f'namespace lilypatch::{game} {{\ninline constexpr char kStartupDialogAsset[]="{asset(game,"hardcoded")}";\n'
    text+=f'inline constexpr patch_core::Sha256Digest kOriginalDialogSha256={{{digest}}};\n'
    text+=f'inline constexpr std::array<std::uint8_t,{len(skeleton)}> kStartupDialogSkeleton={{'+','.join(str(b) for b in skeleton)+'};\n'
    text+='inline constexpr std::array<const char*,8> kStartupDialogTextIds={'+','.join(json.dumps(k) for k in IDS)+'};\n'
    source = doc['source']
    static_label_alias = 'true' if game == 'th14' else 'false'
    text+=f'inline constexpr new_engine::StartupDialogProfile kStartupDialogProfile{{"{game}_100b","lilypatch/{game}/hardcoded",'
    text+=f'{source["original_bytes"]},kOriginalDialogSha256,kStartupDialogSkeleton,kStartupDialogTextIds,'
    text+=f'{source["resource_id"]},kStartupDialogAsset,{static_label_alias}}};\n'
    return text+'}\n'

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game',choices=('th14','th15'),required=True)
    modes=parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--emit-profile',type=Path);modes.add_argument('--guard',action='store_true')
    args=parser.parse_args()
    if args.guard:print(json.dumps(guard(args.game)))
    else:args.emit_profile.write_text(profile(args.game),encoding='utf-8')
