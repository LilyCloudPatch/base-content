"""Validate the TH14 bootstrap snapshot and hand its verified bytes to the base builder."""
import argparse
import base64
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from content_source import (
    exact_keys, load_json, load_source_manifest, th14_source_origin, validate_image_guard_rows, verify_source_entries,
)
from cpp_profile import direct_image_locks

CONTENT = Path(__file__).resolve().parents[1]
ANM_GUARDS = CONTENT / 'image-guards/th14_100b.json'
DIRECT_GUARDS = CONTENT / 'image-guards/direct-help-th14_100b.json'


def verify(source: Path):
    manifest = load_source_manifest(source)
    origin = th14_source_origin(manifest)
    return verify_source_entries(source, manifest["resources"], origin["resource_count"], origin["total_bytes"],
                                 case_sensitive=False)


def verify_image_guards(resources, image_guard_path=ANM_GUARDS):
    anm = load_json(image_guard_path)
    direct = load_json(DIRECT_GUARDS)
    identity = 'schema target_id game_archive_file game_archive_sha256'
    exact_keys(anm, identity + ' resources', 'TH14 ANM guards')
    exact_keys(direct, identity + ' direct_resources', 'TH14 direct image guards')
    archive_hash = direct['game_archive_sha256']
    if (anm['schema'] != 'lilypatch.th14.image-guards.v1' or
            direct['schema'] != 'lilypatch.th14.direct-image-guards.v1' or
            anm['target_id'] != direct['target_id'] or direct['target_id'] != 'th14_100b' or
            anm['game_archive_file'] != direct['game_archive_file'] or direct['game_archive_file'] != 'th14.dat' or
            str(anm['game_archive_sha256']).upper() != archive_hash or
            not isinstance(archive_hash, str) or not re.fullmatch('[0-9A-F]{64}', archive_hash)):
        raise ValueError('TH14 image guard identity mismatch')

    if not isinstance(anm['resources'], list):
        raise ValueError('invalid TH14 ANM guard list')
    # Preserve the spelling accepted by TH14's existing PowerShell builder.
    for row in anm['resources']:
        if not isinstance(row, dict):
            raise ValueError('invalid TH14 ANM guard row')
        for field in ('resource_path', 'source_archive'):
            if isinstance(row.get(field), str):
                row[field] = row[field].lower()
        for field in ('source_archive_sha256', 'original_sha256'):
            if isinstance(row.get(field), str):
                row[field] = row[field].upper()
    validate_image_guard_rows(resources, anm['resources'], direct['direct_resources'], with_crop=False)
    return anm['resources'], direct['direct_resources']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, nargs='?', default=CONTENT / 'source')
    parser.add_argument('--image-guards', type=Path, default=ANM_GUARDS)
    parser.add_argument('--emit-profile', type=Path)
    args = parser.parse_args()
    try:
        resources = verify(args.source)
        anm, direct = verify_image_guards(resources, args.image_guards)
        if args.emit_profile:
            header = ('#pragma once\n#include "direct_png.hpp"\nnamespace lilypatch::th14 {\n'
                      + direct_image_locks(direct) + '}\n')
            args.emit_profile.parent.mkdir(parents=True, exist_ok=True)
            args.emit_profile.write_text(header, encoding='utf-8')
            return
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(dict(resources=[
        dict(resource=item['resource_path'].lower(), encoding=item['source_encoding'], sha256=item['sha256'].upper(),
             payload=base64.b64encode(blob).decode('ascii'))
        for item, blob in resources
    ], image_guards=anm, direct_resources=direct), separators=(',', ':')))


if __name__ == "__main__":
    main()
