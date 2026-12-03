"""Compile locked TH08 translation images and trusted ANM placement metadata.

Normal builds read only the imported source and the audited metadata lock. Original
ANMs are read solely by verify_original during explicit import/offline regression.
"""
import json
from pathlib import Path
import struct
import sys
from translation_source import SOURCE, read_source_snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'tools'))
from content_source import digest as sha
from sparse_image_delivery import Recipes
from cpp_profile import sha256_initializer
from image_formats import rgba_png_size as png_size
from legacy_anm import ENTRY_SIZE, read_entry, read_name, read_sprite, read_texture
from locked_file import read_locked_asset, relative_source_files

IMAGE_LOCK = Path(__file__).resolve().parents[1] / 'images/th08_100d.json'
COMPLETE_SOURCE = Path(__file__).resolve().parents[1] / 'source/complete-images'


def _image_recipe(translation, snapshot):
    imported = {row['path']: row for row in translation['files']}
    recipe_bytes = IMAGE_LOCK.read_bytes()
    lock = json.loads(recipe_bytes.decode('utf-8'))
    if (lock['schema'] != 'lilypatch.th08.anm-images.v1' or lock['research_only'] is not True or
            lock['game_id'] != 'th08' or lock['target_id'] != 'th08_100d'):
        raise ValueError('unsupported TH08 image lock')
    result = []
    seen = set()
    for entry in lock['resources']:
        identity=(entry['archive_path'],entry['name'])
        if (identity in seen or any(not p.startswith('data/') or '..' in p or '\\' in p
                                    for p in identity) or not entry['archive_path'].endswith('.anm')):
            raise ValueError('unsafe/duplicate image placement')
        seen.add(identity)
        source_name = entry['source']
        if source_name not in imported:
            raise ValueError('image source must be in the approved translation snapshot')
        data = snapshot[source_name]
        if (entry['source_sha256'] != imported[source_name]['sha256'] or
                png_size(data) != (entry['source_width'], entry['source_height'])):
            raise ValueError('translation PNG identity/geometry mismatch')
        if (entry['version'], entry['has_data']) != (3, 1) or entry['format'] not in (1, 5) or entry['texture_format'] != entry['format']:
            raise ValueError('unverified TH08 ANM version/format')
        w, h = entry['width'], entry['height']
        regions=entry['sprite_regions']
        if entry['composition']=='whole_texture':
            if regions:
                raise ValueError('whole texture must not have sparse sprites')
        elif entry['composition']=='sparse_sprites':
            if len(regions)!=entry['sprites'] or not 0<len(regions)<=1024:
                raise ValueError('sparse texture requires the complete bounded sprite table')
            ids=set()
            for region in regions:
                if len(region)!=5 or any(type(v) is not int for v in region):
                    raise ValueError('sprite region must have integer ID and geometry')
                ident,x,y,rw,rh=region
                if ident in ids or ident<0 or min(x,y)<0 or min(rw,rh)<=0 or x+rw>w or y+rh>h:
                    raise ValueError('invalid/duplicate sprite region')
                ids.add(ident)
        else:
            raise ValueError('unverified ANM image composition')
        if not (0 < entry['source_width'] <= w and 0 < entry['source_height'] <= h):
            raise ValueError('translation canvas exceeds original texture')
        if ((w, h) != (entry['texture_width'], entry['texture_height']) or entry['pixel_length'] != (4 if entry['format']==1 else 2)*w*h or
                not 0 <= entry['entry_offset'] < entry['pixel_offset'] or
                entry['pixel_offset']+entry['pixel_length'] > entry['archive_length']):
            raise ValueError('image placement outside verified texture/archive')
        for key in ('archive_sha256', 'pixel_sha256', 'source_sha256'):
            if len(bytes.fromhex(entry[key])) != 32:
                raise ValueError('invalid image SHA-256')
        result.append((entry, data))
    if not result:
        raise ValueError('empty image lock')
    image_assets(result)
    return result, sha(recipe_bytes)


def read_image_recipe(source=SOURCE):
    return _image_recipe(*read_source_snapshot(source))


def import_recipe(source=SOURCE):
    recipe, _ = read_image_recipe(source)
    return recipe


def image_assets(placements):
    """One DB PNG may serve multiple independently guarded ANM placements."""
    assets={}
    fields=('source','source_sha256','source_width','source_height','width','height',
            'pixel_sha256','pixel_length','format','texture_format','composition','sprite_regions')
    for entry,png in placements:
        if entry['name'] in assets:
            other,payload=assets[entry['name']]
            if payload!=png or any(entry[k]!=other[k] for k in fields):
                raise ValueError('shared image has conflicting source, geometry, guard or composition')
        else:
            assets[entry['name']]=(entry,png)
    return list(assets.values())


def build_images(source=COMPLETE_SOURCE, *, upstream_snapshot=None):
    """Normal build: hash-locked complete artwork only; no original ANM reads."""
    if upstream_snapshot is None:
        upstream_snapshot = read_source_snapshot()
    recipe, recipe_sha = _image_recipe(*upstream_snapshot)
    recipe_assets = image_assets(recipe)
    lock=json.loads((source/'source-manifest.json').read_text('utf-8'))
    if (lock['schema']!='lilypatch.th08.complete-images.v1' or lock['game_id']!='th08' or
            lock['target_id']!='th08_100d' or lock['recipe_sha256']!=recipe_sha or
            len(lock['resources'])!=len(recipe_assets)):
        raise ValueError('complete image source/recipe binding mismatch')
    assets={}
    expected={'source-manifest.json'}
    for (entry,_),row in zip(recipe_assets,lock['resources']):
        if (set(row)!=set(('resource_path','file','byte_length','sha256','width','height',
                         'native_sha256','upstream_sha256','original_pixel_sha256','derivation')) or
                row['resource_path']!=entry['name'] or row['file']!=entry['name'] or
                row['upstream_sha256']!=entry['source_sha256'] or
                row['original_pixel_sha256']!=entry['pixel_sha256'] or
                row['derivation']!=entry['composition'] or
                (row['width'],row['height'])!=(entry['width'],entry['height'])):
            raise ValueError('complete image provenance/geometry mismatch')
        path=source/row['file']
        if not path.resolve().is_relative_to(source.resolve()):
            raise ValueError('complete image escapes source')
        data=read_locked_asset(path, row)
        if (png_size(data)!=(entry['width'],entry['height']) or
                len(bytes.fromhex(row['native_sha256']))!=32):
            raise ValueError('complete PNG geometry/native hash mismatch')
        expected.add(row['file'])
        assets[entry['name']]=(row,data)
    if set(relative_source_files(source)) != expected:
        raise ValueError('complete image source has missing/extra files')
    return [(dict(entry,source_width=entry['width'],source_height=entry['height'],
                  complete_sha256=assets[entry['name']][0]['sha256'],
                  native_sha256=assets[entry['name']][0]['native_sha256']),assets[entry['name']][1])
            for entry,_ in recipe]


def profile_source(images):
    rows = []
    sparse = Recipes('th08', mode='ReplaceIfVisible', argb4444_format='Argb4444Nearest')
    for e, _ in images:
        values = [json.dumps(e['archive_path']), json.dumps(e['name']), str(e['archive_length']),
                  sha256_initializer(e['archive_sha256']), str(e['entry_offset']), str(e['pixel_offset']),
                  str(e['pixel_length']), sha256_initializer(e['pixel_sha256']), str(e['width']), str(e['height']), str(e['format'])]
        field = sparse.field(e['name'], e['width'], e['height'], e['format'],
                             (r[1:] for r in e['sprite_regions']))
        rows.append('    {'+','.join(values)+field+'}')
    return ('// Generated trusted TH08 ANM placement; no original pixels/scripts.\n#pragma once\n'
            '#include "anm_images.hpp"\nnamespace lilypatch::th08 {\n'
            + sparse.declarations()
            + f'inline constexpr std::array<AnmImageProfile,{len(rows)}> kAnmImages{{{{\n'+',\n'.join(rows)+'\n}};\n}\n')


def verify_original(data, entry):
    if len(data) != entry['archive_length'] or sha(data) != entry['archive_sha256']:
        raise ValueError('original ANM identity mismatch')
    at = 0
    found = False
    while True:
        values, limit = read_entry(data, at)
        ns, nc, _, w, h, fmt, _, name, _, _, version, _, texture, flags, nxt, _ = values
        if limit == at+ENTRY_SIZE:
            raise ValueError('empty ANM entry')
        name, _ = read_name(data, at+name, limit)
        if at == entry['entry_offset']:
            tf, tw, th, pixel_at, length = read_texture(data, at+texture, limit)
            if (name, w, h, fmt, version, flags&65535, ns, nc) != (
                    entry['name'], entry['width'], entry['height'], entry['format'], 3, 1, entry['sprites'], entry['scripts']):
                raise ValueError('original ANM entry metadata')
            if (tf, tw, th, length, pixel_at) != (entry['format'], w, h, entry['pixel_length'], entry['pixel_offset']):
                raise ValueError('original THTX metadata')
            if sha(data[pixel_at:pixel_at+length]) != entry['pixel_sha256']:
                raise ValueError('original THTX pixel identity')
            if entry['composition']=='sparse_sprites':
                actual=[]
                for index in range(ns):
                    _, (ident,x,y,rw,rh)=read_sprite(data, at, limit, index, ENTRY_SIZE)
                    if any(not v.is_integer() for v in (x,y,rw,rh)):
                        raise ValueError('unverified fractional sprite geometry')
                    x,y,rw,rh=map(int,(x,y,rw,rh))
                    if min(x,y)<0 or min(rw,rh)<=0 or x+rw>w or y+rh>h:
                        raise ValueError('original sprite outside texture')
                    if all((data[pixel_at+4*(cy*w+cx)+3]==255 if fmt==1 else
                            struct.unpack_from('<H',data,pixel_at+2*(cy*w+cx))[0]>>12==15)
                           for cy in range(y,y+rh) for cx in range(x,x+rw)):
                        raise ValueError('opaque sparse destination requires independent blend verification')
                    actual.append([ident,x,y,rw,rh])
                if actual!=entry['sprite_regions']:
                    raise ValueError('original sprite table mismatch')
            found = True
        if not nxt:
            break
        at += nxt
    if not found:
        raise ValueError('missing locked image entry')
