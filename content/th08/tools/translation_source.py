"""Import and verify the user-approved thpatch TH08 content snapshot.

JS extensions in this snapshot contain JSON data; no script is executed.
The upstream mirror is read only by bootstrap, never by normal builds.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import NamedTuple

CONTENT = Path(__file__).resolve().parents[1]
SOURCE = CONTENT/'source/thpatch'
LOCK = CONTENT/'thpatch-source-lock.json'
INHERITED_SOURCE = CONTENT/'source/thpatch-inherited-strings.json'
INHERITED_LOCK = CONTENT/'thpatch-inherited-strings-lock.json'
JSON_FILES = {'musiccmt.js', 'spells.js', 'spellcomments.js'}
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from json_objects import unique_json_object
from locked_file import read_locked_asset, relative_source_files


def parse_source_json(data):
    return json.loads(data.decode('utf-8'), object_pairs_hook=lambda pairs: unique_json_object(
        pairs, duplicate_key_error='duplicate content JSON key'))


def read_json(path):
    return parse_source_json(path.read_bytes())


def load_lock():
    lock = read_json(LOCK)
    if (lock['schema'] != 'lilypatch.th08.translation-source.v1' or lock['game_id'] != 'th08' or
            lock['license']['id'] != 'CC-BY-SA-4.0'):
        raise ValueError('unsupported TH08 source lock')
    names = set()
    for row in lock['files']:
        path = row['path']
        if (path in names or '\\' in path or Path(path).is_absolute() or
                any(part in ('', '.', '..') for part in path.split('/')) or
                Path(path).suffix not in ('.png', '.jpg', '.jdiff') and path not in JSON_FILES or
                len(bytes.fromhex(row['sha256'])) != 32 or row['byte_length'] <= 0):
            raise ValueError('invalid/duplicate translation source entry')
        names.add(path)
    if not names:
        raise ValueError('empty translation source lock')
    return lock


def _verified_files(source, lock):
    source = source.resolve()
    actual = set(relative_source_files(source))
    if actual != {row['path'] for row in lock['files']}:
        raise ValueError('translation snapshot file set mismatch')
    for row in lock['files']:
        path = source/row['path']
        if not path.resolve().is_relative_to(source) or path.is_symlink():
            raise ValueError('translation snapshot link escapes source')
        try:
            data = read_locked_asset(path, row)
        except ValueError as error:
            raise ValueError('translation source identity mismatch: '+row['path']) from error
        if row['path'] in JSON_FILES or path.suffix == '.jdiff':
            if not isinstance(parse_source_json(data), dict):
                raise ValueError('translation data must be a JSON object')
        yield row['path'], data


def verify_source(source=SOURCE):
    lock = load_lock()
    for _ in _verified_files(source, lock):
        pass
    return lock


def read_source_snapshot(source=SOURCE):
    """Return the source lock and the exact bytes it validated, keyed by path."""
    lock = load_lock()
    return lock, dict(_verified_files(source, lock))


class InheritedSnapshot(NamedTuple):
    strings: dict[str, str]
    sha256: str


def read_inherited_snapshot(source=INHERITED_SOURCE) -> InheritedSnapshot:
    """Read the selected TH08 values and SHA-256 of their verified source.

    The upstream dictionary and its address tables are never runtime inputs.
    This separate snapshot does not change the byte-exact 93-file TH08 import.
    """
    lock = read_json(INHERITED_LOCK)
    if (lock['schema'] != 'lilypatch.th08.inherited-strings.v1' or
            lock['game_id'] != 'th08' or lock['license']['id'] != 'CC-BY-SA-4.0' or
            lock['selection']['path'] != 'source/thpatch-inherited-strings.json'):
        raise ValueError('unsupported TH08 inherited string lock')
    if source.is_symlink():
        raise ValueError('inherited string source link rejected')
    row = lock['selection']
    try:
        data = read_locked_asset(source, row)
    except ValueError as error:
        raise ValueError('inherited string source identity mismatch') from error
    strings = parse_source_json(data)
    if (not isinstance(strings, dict) or set(strings) != set(row['ids']) or
            not strings or any(not isinstance(v, str) or not v for v in strings.values())):
        raise ValueError('inherited string selection mismatch')
    return InheritedSnapshot(strings, row['sha256'])


def verify_inherited_strings(source=INHERITED_SOURCE):
    return read_inherited_snapshot(source).strings


def bootstrap(mirror, output=SOURCE):
    mirror, output = mirror.resolve(), output.resolve()
    if output != SOURCE.resolve() or output.exists() or mirror == output or mirror.is_relative_to(output):
        raise ValueError('bootstrap requires an absent canonical self-owned source')
    lock = load_lock()
    actual = set(relative_source_files(mirror))
    if actual != {row['path'] for row in lock['files']}:
        raise ValueError('upstream mirror file set differs from approved snapshot')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thpatch-import-', dir=output.parent) as temporary:
        stage = Path(temporary)/'snapshot'
        stage.mkdir()
        for row in lock['files']:
            source = mirror/row['path']
            if source.is_symlink() or not source.resolve().is_relative_to(mirror):
                raise ValueError('upstream content link rejected')
            try:
                data = read_locked_asset(source, row)
            except ValueError as error:
                raise ValueError('upstream identity mismatch: '+row['path']) from error
            destination = stage/row['path']
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        verify_source(stage)
        os.replace(stage, output)
    print(f"Imported {len(lock['files'])} TH08 translation files; mirror unchanged.")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('bootstrap', 'verify'))
    parser.add_argument('--mirror', type=Path)
    args = parser.parse_args()
    if args.operation == 'bootstrap':
        if not args.mirror:
            parser.error('bootstrap requires --mirror')
        bootstrap(args.mirror)
    else:
        lock = verify_source()
        strings = verify_inherited_strings()
        print(f"Verified {len(lock['files'])} locked TH08 files and {len(strings)} inherited TH08 strings.")
