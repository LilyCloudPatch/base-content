"""Compile trusted TH08 visual metadata. No upstream/game/Pillow build inputs."""
import json
import math
from pathlib import Path
import re

from image_compile import IMAGE_LOCK
from cpp_profile import sha256_initializer

CONTENT = Path(__file__).resolve().parents[1]
LOCK = CONTENT/'packages/alphes/texture-lock.json'
VISUAL = CONTENT/'packages/alphes/visual-lock.json'
EXTRA_MIDBOSS = 'data/face/st08m/face_st08mno.png'
CLIPPED_CANVASES = {
    'data/face/st03/face_st03an.png': (128, 280),
    'data/face/st03/face_st03n2.png': (128, 280),
    'data/face/st05/face_st05ls.png': (256, 306),
    EXTRA_MIDBOSS: (128, 280),
}


def profiles(textures=None, visual=None):
    textures = json.loads(LOCK.read_text('utf-8')) if textures is None else textures
    visual = json.loads(VISUAL.read_text('utf-8')) if visual is None else visual
    if (textures['schema'], visual['schema'], textures['game_id'], visual['game_id'],
            textures['target_id'], visual['target_id']) != ('lilypatch.th08.alphes-textures.v1',
            'lilypatch.th08.alphes-visuals.v1','th08','th08','th08_100d','th08_100d'):
        raise ValueError('unsupported TH08 visual locks')
    if textures['upstream_commit'] != visual['upstream_commit'] or visual['event_counts'] != dict(position=27,move=81):
        raise ValueError('visual provenance/count mismatch')
    result, seen, counts = [], set(), dict(position=0,move=0)
    clipped = set()
    for p, v in zip(textures['placements'], visual['entries']):
        old, new = p['original'], p['replacement']; pixel = old['pixels']
        if any(p[k] != v[k] for k in ('resource_path','archive_path')) or old['entry_offset'] != v['entry_offset']:
            raise ValueError('visual/texture placement mismatch')
        key = p['archive_path'], old['entry_offset']
        if (key in seen or not re.fullmatch(r'data/[a-z0-9_]+\.anm',key[0]) or
                not re.fullmatch(r'data/[a-z0-9_./]+\.png', p['resource_path']) or
                any(s in ('','.','..') for s in p['resource_path'].split('/'))):
            raise ValueError('unsafe/duplicate visual mapping')
        seen.add(key)
        fmt = old['texture_format']; w,h = old['texture_width'],old['texture_height']
        if (old['version'] != 3 or fmt not in (1,3,5) or old['format'] != fmt or
                pixel['byte_length'] != w*h*(4 if fmt == 1 else 2) or
                not 64 <= old['entry_offset']+64 <= pixel['offset']-16 or
                pixel['offset']+pixel['byte_length'] > p['archive_guard']['byte_length']):
            raise ValueError('invalid original texture span/format')
        for guard in (pixel,p['archive_guard']):
            if not re.fullmatch('[0-9A-F]{64}',guard['sha256']): raise ValueError('invalid visual guard')
        if any(type(value) is not int or not 0<value<=4096 for value in (w,h,new['width'],new['height'],new['texture_width'],new['texture_height'])):
            raise ValueError('unbounded visual texture geometry')
        for key in ('entry_index','sprite_base','script_base'):
            if type(v[key]) is not int or not 0<=v[key]<4096: raise ValueError('unbounded native table index')
        if len(new['sprites']) != len(old['sprites']) or [s[0] for s in new['sprites']] != [s[0] for s in old['sprites']]:
            raise ValueError('sprite identity/order changed')
        if any(not math.isfinite(x) or not 0<=x<=4096 for sprite in new['sprites'] for x in sprite[1:]):
            raise ValueError('unbounded sprite geometry')
        event_offsets = set()
        for e in v['events']:
            kind = e['kind']; length = {'position':20,'move':28}.get(kind)
            at = e['instruction_offset']
            if (not length or at in event_offsets or not old['entry_offset']+64<=at<=pixel['offset']-16-length or
                    type(e['time']) is not int or not -32768<=e['time']<=32767):
                raise ValueError('invalid finite visual event')
            event_offsets.add(at);counts[kind]+=1
            for side in ('original','replacement'):
                a=e[side]
                if len(a['position']) != 3 or any(not math.isfinite(x) or abs(x)>4096 for x in a['position']):
                    raise ValueError('invalid visual position')
                if kind == 'move' and (type(a['frames']) is not int or not 1<=a['frames']<=3600):
                    raise ValueError('invalid movement duration')
            if kind == 'move' and e['original']['interpolation'] != e['replacement']['interpolation']:
                raise ValueError('movement interpolation changed')
        coupled = bool(v['events']) or any(old[k] != new[k] for k in new)
        if type(v['coupled']) is not bool or v['coupled'] != coupled:
            raise ValueError('inconsistent coupled visual entry')
        path = p['resource_path']
        if path in CLIPPED_CANVASES:
            width, height = CLIPPED_CANVASES[path]
            if (path in clipped or not coupled or fmt != 1 or (w,h) != (width,256) or
                    (new['width'],new['height'],new['texture_width'],new['texture_height']) != (width,height,width,height) or
                    not new['sprites'] or any(s[1:] != [1,1,width-2,height] for s in new['sprites'])):
                raise ValueError('unreviewed alphes sprite clipping geometry: '+path)
            clipped.add(path)
        if path == EXTRA_MIDBOSS and (p['archive_path'] != 'data/face_st08m.anm' or len(v['events']) != 6 or
                any(s[1:] != [1,1,126,254] for s in old['sprites'])):
            raise ValueError('unreviewed Extra midboss bottom alignment')
        result.append((p,v))
    if len(result)!=168 or len(textures['placements'])!=168 or len(visual['entries'])!=168 or counts!=dict(position=27,move=81):
        raise ValueError('incomplete reviewed visual inventory')
    if clipped != CLIPPED_CANVASES.keys():
        raise ValueError('incomplete alphes sprite clipping inventory')
    return result


def image_row(p):
    o=p['original'];pixel=o['pixels']
    values=[json.dumps(p['archive_path']),json.dumps(p['resource_path']),str(p['archive_guard']['byte_length']),
        sha256_initializer(p['archive_guard']['sha256']),str(o['entry_offset']),str(pixel['offset']),str(pixel['byte_length']),
        sha256_initializer(pixel['sha256']),str(o['texture_width']),str(o['texture_height']),str(o['texture_format'])]
    return '{'+','.join(values)+'}'


def floats(values):
    return '{'+','.join(format(float(x),'.9e')+'f' for x in values)+'}'


def profile_source():
    rows=profiles();lines=['// Trusted local visual constants; no ANM/script payloads.', '#pragma once',
        '#include "portrait_images.hpp"','#include "image_profile.hpp"','namespace lilypatch::th08 {']
    event_index=0
    for n,(p,v) in enumerate(rows):
        replacement=p['replacement']
        sprites=['    {'+str(int(s[0]))+','+floats(s[1:])+'}' for s in replacement['sprites']]
        lines.extend([f'inline constexpr std::array<PortraitSprite,{len(sprites)}> kPortraitSprites{n}{{{{',',\n'.join(sprites),'}};'])
        events=[]
        for e in v['events']:
            a,b=e['original'],e['replacement'];kind='Position' if e['kind']=='position' else 'Move'
            position=b['position']
            if p['resource_path'] == EXTRA_MIDBOSS:
                # The dialogue sprite is top-anchored. Keep the original
                # lower edge after the approved one-row clipping.
                clipped_height=replacement['height']-replacement['sprites'][0][2]
                original_height=p['original']['sprites'][0][4]
                position=[position[0],a['position'][1]+original_height-clipped_height,position[2]]
            events.append('    {'+','.join([str(e['instruction_offset']),str(e['time']),'PortraitMotionKind::'+kind,
                floats(a['position']),floats(position),str(a.get('frames',0)),str(b.get('frames',0)),str(a.get('interpolation',0)),str(event_index)])+'}')
            event_index+=1
        lines.extend([f'inline constexpr std::array<PortraitMotion,{len(events)}> kPortraitMotions{n}{{{{',',\n'.join(events),'}};'])
    lines.append('inline constexpr std::array<AnmImageProfile,168> kAlphesImages{{')
    lines.append(',\n'.join('    '+image_row(p) for p,_ in rows));lines.append('}};')
    lines.append('inline constexpr std::array<PortraitEntryProfile,168> kPortraitEntries{{')
    for n,(p,v) in enumerate(rows):
        r=p['replacement']
        lines.append('    {'+','.join([f'kAlphesImages[{n}]',str(v['entry_index']),str(v['sprite_base']),str(v['script_base']),
            str(r['width']),str(r['height']),str(r['texture_width']),str(r['texture_height']),f'kPortraitSprites{n}',
            f'kPortraitMotions{n}',str(v['coupled']).lower(),str(p['resource_path'] in CLIPPED_CANVASES).lower()])+'}'+(',' if n+1<len(rows) else ''))
    lines.append('}};')
    base=json.loads(IMAGE_LOCK.read_text('utf-8'))['resources'];ordered=[]
    indexed={(p['archive_path'],p['original']['entry_offset']):n for n,(p,_) in enumerate(rows)}
    used=set()
    for i,b in enumerate(base):
        key=b['archive_path'],b['entry_offset']
        if key in indexed:
            n=indexed[key];p=rows[n][0];o=p['original']
            if (b['name'],b['pixel_sha256'],b['pixel_length'],b['width'],b['height'],b['format']) != (
                    p['resource_path'],o['pixels']['sha256'],o['pixels']['byte_length'],o['texture_width'],o['texture_height'],o['format']):
                raise ValueError('base/optional placement conflict')
            ordered.append(f'kAlphesImages[{n}]');used.add(key)
        else:ordered.append(f'kAnmImages[{i}]')
    ordered.extend(f'kAlphesImages[{n}]' for n,(p,_) in enumerate(rows) if (p['archive_path'],p['original']['entry_offset']) not in used)
    lines.extend([f'inline constexpr std::array<AnmImageProfile,{len(ordered)}> kAllAnmImages{{{{',
        ',\n'.join('    '+row for row in ordered),'}};','}'])
    return '\n'.join(lines)+'\n'
