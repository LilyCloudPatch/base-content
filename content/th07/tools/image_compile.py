"""Normal builds consume owned complete artwork and static locks, never game/mirror inputs."""
import json
from pathlib import Path
import sys

CONTENT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CONTENT.parent/'tools'))
from content_source import digest as sha
from sparse_image_delivery import Recipes, TH07_ALPHES_SELECTION_PATHS
from cpp_profile import sha256_initializer
from image_formats import rgba_png_size as png_size, baseline_vga_jpeg_size as jpeg_size
from locked_file import read_locked_asset, relative_source_files


def load_images(verify_snapshots=False):
    recipe_data = (CONTENT/'images/th07_100b.json').read_bytes(); recipe = json.loads(recipe_data)
    source = CONTENT/'source/complete-images'
    manifest = json.loads((source/'source-manifest.json').read_bytes())
    if (recipe['schema'] != 'lilypatch.th07.image-recipe.v1' or recipe['game_id'] != 'th07' or recipe['target_id'] != 'th07_100b' or
            recipe['composition'] != 'native_sprite_auto_v1' or manifest['schema'] != 'lilypatch.th07.complete-images.v1' or
            manifest['game_id'] != 'th07' or manifest['target_id'] != 'th07_100b' or
            manifest['recipe_sha256'] != sha(recipe_data) or not manifest['redistribution_basis'].startswith('CC BY-SA 4.0;') or
            len(recipe['placements']) != 24 or len(manifest['resources']) != 25):
        raise ValueError('unreviewed TH07 image source')
    placements = {p['name']: p for p in recipe['placements']}
    if len(placements) != 24 or [r['resource_path'] for r in manifest['resources']] != [p['name'] for p in recipe['placements']]+['data/title/phantasm.jpg']:
        raise ValueError('duplicate image placement')
    expected = {'source-manifest.json'}; rows = []; snapshots = set()
    for row in manifest['resources']:
        path = row['resource_path']
        if path != row['file'] or not path.startswith('data/') or '..' in path or '\\' in path or path in expected:
            raise ValueError('unsafe/duplicate complete artwork')
        expected.add(path)
        size = row['byte_length']
        if type(size) is not int or not 0 <= size <= 16*1024*1024:
            raise ValueError('complete artwork identity')
        payload = read_locked_asset(source/path, row)
        up = row['upstream']; snap_path = CONTENT/'source/image-snapshots'/up['path']
        if '..' in up['path'] or '\\' in up['path'] or up['path'].startswith('/') or up['path'] != ('phantasm.jpg' if row['encoding']=='JPEG' else path):
            raise ValueError('unsafe snapshot path')
        snapshots.add(up['path'])
        if (len(bytes.fromhex(up['sha256'])) != 32 or not 0 < up['byte_length'] <= 16*1024*1024 or
                up['url'] != 'https://srv.thpatch.net/lang_zh-hans/th07/'+up['path']):
            raise ValueError('approved artwork snapshot identity')
        if verify_snapshots:
            read_locked_asset(snap_path, up)
        if row['encoding'] == 'PNG':
            p = placements[path]
            if (png_size(payload) != (row['width'], row['height']) or (row['width'], row['height']) != (p['width'], p['height']) or
                    p['version'] != 2 or p['format'] not in (1, 5) or p['pixel_length'] != p['width']*p['height']*(4 if p['format'] == 1 else 2) or
                    row['original_guard'] != dict(byte_length=p['pixel_length'], sha256=p['pixel_sha256'])):
                raise ValueError('original texture/complete image binding')
        elif path != 'data/title/phantasm.jpg' or row['encoding'] != 'JPEG' or jpeg_size(payload) != (row['width'], row['height']):
            raise ValueError('unverified image encoding/path')
        rows.append((row, payload))
    if set(relative_source_files(source)) != expected:
        raise ValueError('extra/missing complete image source')
    snapshot_root = CONTENT/'source/image-snapshots'
    if verify_snapshots and set(relative_source_files(snapshot_root)) != snapshots:
        raise ValueError('extra/missing approved artwork snapshot')
    return recipe, rows


def emit_profile(output):
    recipe, rows = load_images()
    optional = json.loads((CONTENT/'packages/alphes/texture-lock.json').read_text('utf-8'))
    if (optional['schema'] != 'lilypatch.th07.alphes-textures.v1' or optional['game_id'] != 'th07' or
            optional['target_id'] != 'th07_100b' or len(optional['placements']) != 31):
        raise ValueError('unreviewed optional image placement lock')
    for p in optional['placements']:
        if (not p['archive_path'].startswith('data/') or not p['archive_path'].endswith('.anm') or
                not p['name'].startswith('data/') or not p['name'].endswith('.png') or
                any('..' in p[k] or '\\' in p[k] for k in ('archive_path', 'name')) or
                p['version'] != 2 or p['format'] not in (1, 3) or
                p['pixel_length'] != p['width']*p['height']*(4 if p['format'] == 1 else 2) or
                not 0 < p['width'] <= 4096 or not 0 < p['height'] <= 4096 or
                not 64 <= p['pixel_offset'] < p['archive_guard']['byte_length'] or
                p['pixel_offset']+p['pixel_length'] > p['archive_guard']['byte_length'] or
                len(bytes.fromhex(p['pixel_sha256'])) != 32 or len(bytes.fromhex(p['archive_guard']['sha256'])) != 32):
            raise ValueError('invalid optional image geometry/guard')
    all_images = {}
    for p in recipe['placements']+optional['placements']:
        key = p['archive_path'], p['entry_offset']
        if key in all_images:
            previous = all_images[key]
            if any(previous[k] != p[k] for k in ('name', 'archive_guard', 'pixel_offset', 'pixel_length',
                                                 'pixel_sha256', 'width', 'height', 'format')):
                raise ValueError('conflicting optional/native texture placement')
        else:
            all_images[key] = p
    sparse = Recipes('th07', mode='Automatic', argb4444_format='Argb4444')
    fields = {p['name']: sparse.field(p['name'], p['width'], p['height'], p['format'],
                    (op['rect'] for op in p['operations'] if op['mode'] != 'outside_source')) for p in recipe['placements']}
    text = '#pragma once\n#include "image_terminal.hpp"\nnamespace lilypatch::th07 {\n' + sparse.declarations()
    # Every non-selection alphes texture uses the same native sprite
    # semantics, regardless of whether a particular slot is drawn in game.
    from sprite_rectangles import rectangles
    optional_fields={}
    for i,p in enumerate(optional['placements']):
        if p['name'] in TH07_ALPHES_SELECTION_PATHS:
            continue
        tag='kAlphesSparse'+str(i)
        entries=','.join('{%d,%d,%d,%d,images::SpriteMode::Automatic}' % r
                         for r in rectangles(p['sprites'],p['width'],p['height']))
        text+='inline constexpr images::SpriteRegion '+tag+'Regions[]={'+entries+'};\n'
        native_format={1:'Bgra8888',3:'Rgb565'}[p['format']]
        text+='inline constexpr images::SparseImageRecipe '+tag+'{images::TextureFormat::'+native_format+','+tag+'Regions,&images::MaterializeSpritePng,"alphes"};\n'
        optional_fields[(p['archive_path'],p['entry_offset'])]=',&'+tag
    for name, placements in (('kAnmImages', recipe['placements']), ('kAlphesImages', optional['placements']),
                              ('kAllAnmImages', list(all_images.values()))):
        text += 'inline constexpr std::array<new_engine::TextureImageProfile,%d> %s={{\n' % (len(placements), name)
        for p in placements:
            extra=fields.get(p['name'],'')
            key=p['archive_path'],p['entry_offset']
            if key in optional_fields:
                extra=(extra or ',nullptr')+optional_fields[key]
            text += '{"%s","%s",%d,%s,%d,%d,%d,%s,%d,%d,%d%s},\n' % (
                p['archive_path'], p['name'], p['archive_guard']['byte_length'], sha256_initializer(p['archive_guard']['sha256']),
                p['entry_offset'], p['pixel_offset'], p['pixel_length'], sha256_initializer(p['pixel_sha256']), p['width'], p['height'], p['format'],
                extra)
        text += '}};\n'
    row = rows[-1][0]; guard = row['original_guard']
    baseline_jpeg = [dict(resource_path='data/title/phantasm.jpg', resolver_path='data/phantasm.jpg', original_guard=guard)]
    jpegs = optional['jpeg_placements']
    if len(jpegs) != 3 or {p['resource_path'] for p in jpegs} != {'data/result/music.jpg', 'data/result/result.jpg', 'data/title/title00.jpg'}:
        raise ValueError('unreviewed optional JPEG profile')
    for p in jpegs:
        if (p['resolver_path'] != 'data/'+p['resource_path'].rsplit('/', 1)[-1] or
                not 0 < p['original_guard']['byte_length'] <= 16*1024*1024 or
                len(bytes.fromhex(p['original_guard']['sha256'])) != 32):
            raise ValueError('invalid original JPEG guard')
    for name, profiles in (('kBaseJpegImages', baseline_jpeg), ('kAlphesJpegImages', jpegs), ('kAllJpegImages', baseline_jpeg+jpegs)):
        text += 'inline constexpr std::array<JpegImageProfile,%d> %s={{\n' % (len(profiles), name)
        for p in profiles:
            text += '{"%s","%s",%d,%s},\n' % (p['resource_path'], p['resolver_path'], p['original_guard']['byte_length'], sha256_initializer(p['original_guard']['sha256']))
        text += '}};\n'
    text += '}\n'
    output.parent.mkdir(parents=True, exist_ok=True)
    if not output.exists() or output.read_text('utf-8') != text:
        output.write_text(text, encoding='utf-8', newline='\n')
    return [(p['name'], 'png-sprites-v1' if (p['archive_path'],p['entry_offset']) in optional_fields else 'png')
            for p in optional['placements']] + [(p['resource_path'], 'jpeg') for p in jpegs]
