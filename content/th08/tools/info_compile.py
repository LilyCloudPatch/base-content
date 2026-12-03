"""Read locked, complete JPEG info artwork. Normal builds use only stdlib."""
import json
from pathlib import Path
from image_compile import sha
from cpp_profile import sha256_initializer
from image_formats import baseline_vga_jpeg_size as jpeg_size
from locked_file import read_locked_asset, relative_source_files
from translation_source import verify_source

CONTENT = Path(__file__).resolve().parents[1]
LOCK = CONTENT/'images/info_100d.json'
COMPLETE = CONTENT/'source/info-jpeg'



def read_info_recipe():
    data = LOCK.read_bytes()
    lock = json.loads(data.decode('utf-8'))
    if (lock['schema'], lock['target_id'], lock['game_id']) != ('lilypatch.th08.info-jpeg.v1', 'th08_100d', 'th08'):
        raise ValueError('unsupported info lock')
    return lock, sha(data)


def build_info(source=COMPLETE, *, upstream_lock=None):
    if upstream_lock is None:
        upstream_lock = verify_source()
    recipe, recipe_sha = read_info_recipe()
    return validate_info_source(source, upstream_lock, recipe, recipe_sha)


def validate_info_source(source, upstream, lock, recipe_sha):
    imported = {r['path']: r for r in upstream['files']}
    manifest = json.loads((source/'source-manifest.json').read_text('utf-8'))
    if (manifest['schema'], manifest['game_id'], manifest['target_id']) != ('lilypatch.th08.info-source.v1','th08','th08_100d'):
        raise ValueError('unsupported info source manifest')
    if manifest['recipe_sha256'] != recipe_sha or len(manifest['resources']) != 3 or len(lock['resources']) != 3:
        raise ValueError('info source/recipe binding')
    expected = {'source-manifest.json'}
    result = []
    for i, (entry, row) in enumerate(zip(lock['resources'], manifest['resources'])):
        name = f'info{i:02}.jpg'
        if (entry['source'] != name or entry['path'] != 'data/title/'+name or
                entry['source_sha256'] != imported[name]['sha256'] or
                row['file'] != name or row['resource_path'] != entry['path'] or
                row['upstream_sha256'] != entry['source_sha256'] or
                row['original_sha256'] != entry['original_sha256'] or
                row['conversion'] != manifest['conversion'] or
                entry['width'] != 640 or entry['height'] != 480 or
                len(bytes.fromhex(entry['original_sha256'])) != 32 or entry['original_length'] <= 0):
            raise ValueError('info provenance/geometry mismatch')
        data = read_locked_asset(source/name, row)
        if jpeg_size(data) != (640, 480):
            raise ValueError('info JPEG geometry mismatch')
        expected.add(name)
        result.append((entry, data))
    if set(relative_source_files(source)) != expected:
        raise ValueError('info source set mismatch')
    return result


def profile_source(images):
    rows = [f'    {{{json.dumps(e["path"])},{e["original_length"]},{sha256_initializer(e["original_sha256"])}}}' for e, _ in images]
    alphes = json.loads((CONTENT/'packages/alphes/texture-lock.json').read_text('utf-8'))
    standalone = alphes['standalone']
    if (alphes['game_id'], alphes['target_id']) != ('th08','th08_100d') or len(standalone) != 1:
        raise ValueError('unreviewed standalone alphes profile')
    p = standalone[0]
    if p['resource_path'] != 'data/title/title00.png' or (p['width'],p['height']) != (640,480):
        raise ValueError('unreviewed standalone PNG geometry')
    title = ('    {'+json.dumps(p['resource_path'])+','+str(p['original_guard']['byte_length'])+','+
        sha256_initializer(p['original_guard']['sha256'])+',true}')
    return ('// Trusted exact original encoded-image spans; no original image bytes.\n#pragma once\n'
            '#include "info_images.hpp"\nnamespace lilypatch::th08 {\n'
            'inline constexpr std::array<InfoImageProfile,3> kInfoImages{{\n'+',\n'.join(rows)+'\n}};\n'
            'inline constexpr std::array<InfoImageProfile,1> kAlphesInfoImages{{\n'+title+'\n}};\n'
            'inline constexpr std::array<InfoImageProfile,4> kAllInfoImages{{\n'+',\n'.join(rows+[title])+'\n}};\n}\n')
