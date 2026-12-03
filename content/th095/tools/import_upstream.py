"""Import the reviewed TH095 language snapshot as owned, static source data."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zlib

ROOT = Path(__file__).resolve().parents[3]
WORKSPACE = ROOT.parent
UPSTREAM = WORKSPACE / 'upstream/lang_zh-hans/th095'
PATCH_ROOT = WORKSPACE / 'upstream/lang_zh-hans'
SOURCE = ROOT / 'content/th095/source'
WORK_ROOT = ROOT / 'build/th095/source-import'

sys.path.insert(0, str(ROOT / 'content/tools'))
from atomic_file import publish_owned_sources, write_atomic
from json_objects import encode_utf8_json, unique_json_object
from locked_file import read_sized_file

TEXT_FILES = {'help.js', 'missions.js', 'musiccmt.js', 'spells.js'}
PATCH_ID = 'lang_zh-hans'
LICENSE = 'CC-BY-SA-4.0'
FILE_INDEX_PATTERN = re.compile(r'^\s*"th095/([^"]+)"\s*:\s*(\d+)\s*,?\s*$', re.MULTILINE)


def parse_json(data):
    def reject_constant(value):
        raise ValueError(f'unsupported JSON constant: {value}')

    return json.loads(data.decode('utf-8'), object_pairs_hook=unique_json_object,
                      parse_constant=reject_constant)


def sha256(data):
    return hashlib.sha256(data).hexdigest().upper()


def regular_files(root):
    if not root.is_dir():
        raise ValueError(f'missing source directory: {root}')
    result = {}
    for path in root.rglob('*'):
        if path.is_symlink():
            raise ValueError(f'symlinks are not accepted: {path}')
        if path.is_file():
            result[path.relative_to(root).as_posix()] = path
    return result


def png_metadata(data):
    signature = b'\x89PNG\r\n\x1a\n'
    if not signature == data[:8] or len(data) > 16 * 1024 * 1024:
        raise ValueError('invalid or oversized PNG')

    offset = len(signature)
    chunk_count = 0
    has_image_data = False
    header = None
    ended = False
    while offset + 12 <= len(data):
        length = int.from_bytes(data[offset:offset + 4], 'big')
        chunk_end = offset + 12 + length
        if chunk_end > len(data):
            raise ValueError('truncated PNG chunk')
        chunk_type = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        expected_crc = int.from_bytes(data[offset + 8 + length:chunk_end], 'big')
        if zlib.crc32(chunk_type + payload) & 0xFFFFFFFF != expected_crc:
            raise ValueError('PNG chunk CRC mismatch')
        if chunk_count == 0:
            if chunk_type != b'IHDR' or length != 13:
                raise ValueError('PNG must begin with IHDR')
            header = payload
        elif chunk_type == b'IHDR':
            raise ValueError('duplicate PNG IHDR')
        if chunk_type == b'IDAT':
            has_image_data = True
        if chunk_type == b'IEND':
            if length != 0:
                raise ValueError('invalid PNG IEND')
            ended = True
            offset = chunk_end
            break
        chunk_count += 1
        offset = chunk_end

    if not ended or offset != len(data) or not has_image_data or header is None:
        raise ValueError('incomplete PNG structure')
    width = int.from_bytes(header[0:4], 'big')
    height = int.from_bytes(header[4:8], 'big')
    bit_depth, color_type, compression, filtering, interlace = header[8:13]
    valid_depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8},
                    4: {8, 16}, 6: {8, 16}}
    if (not 0 < width <= 4096 or not 0 < height <= 4096 or
            bit_depth not in valid_depths.get(color_type, set()) or
            compression != 0 or filtering != 0 or interlace not in (0, 1)):
        raise ValueError('unsupported PNG IHDR')
    return dict(width=width, height=height, bit_depth=bit_depth,
                color_type=color_type, interlace=interlace)


def source_records():
    patch_data = (PATCH_ROOT / 'patch.js').read_bytes()
    patch = parse_json(patch_data)
    if (patch.get('id') != PATCH_ID or patch.get('title') != 'Simplified Chinese language pack' or
            'https://srv.thpatch.net/lang_zh-hans/' not in patch.get('servers', [])):
        raise ValueError('upstream patch identity does not match lang_zh-hans')

    file_index_data = (PATCH_ROOT / 'files.js').read_bytes()
    index = {}
    for path, checksum in FILE_INDEX_PATTERN.findall(file_index_data.decode('utf-8')):
        if path in index:
            raise ValueError(f'duplicate upstream file index path: {path}')
        index[path] = int(checksum)
    index = {path.removeprefix('th095/'): checksum for path, checksum in index.items()}
    files = regular_files(UPSTREAM)
    missing = sorted(set(index) - set(files))
    if missing:
        raise ValueError(f'upstream index references missing files: {missing}')

    actual_text = {path for path in files if Path(path).suffix.lower() == '.js'}
    if actual_text != TEXT_FILES:
        raise ValueError(f'unexpected TH095 text files: {sorted(actual_text)}')
    actual_images = {path for path in files if Path(path).suffix.lower() == '.png'}
    if len(actual_images) != 60 or len(files) != 64 or set(files) != actual_text | actual_images:
        raise ValueError('expected exactly four static JSON tables and 60 PNG files')
    records = []
    indexed_count = 0
    outputs = {}
    for relative in sorted(files):
        raw = files[relative].read_bytes()
        crc = zlib.crc32(raw) & 0xFFFFFFFF
        if relative in index and crc != index[relative]:
            raise ValueError(f'upstream CRC mismatch: {relative}')
        indexed_count += int(relative in index)
        if relative in TEXT_FILES:
            document = parse_json(raw)
            if not isinstance(document, dict):
                raise ValueError(f'text source must be a JSON object: {relative}')
            owned_path = f'text/{Path(relative).stem}.json'
            kind = 'static-json'
            image = None
        elif Path(relative).suffix.lower() == '.png':
            owned_path = f'images/{relative}'
            kind = 'png'
            image = png_metadata(raw)
        else:
            raise ValueError(f'unreviewed upstream file type: {relative}')
        outputs[owned_path] = raw
        record = dict(path=relative, owned_path=owned_path, kind=kind,
                      byte_length=len(raw), sha256=sha256(raw))
        if relative in index:
            record['upstream_crc32'] = crc
        if image is not None:
            record['image'] = image
        records.append(record)

    lock = dict(
        schema='lilypatch.th095.source.v1',
        source='Local thpatch lang_zh-hans mirror, as identified by patch.js',
        source_identity_status='local_snapshot_locked; indexed CRCs checked locally; remote bytes not independently verified',
        patch_id=PATCH_ID,
        patch_title=patch['title'],
        server='https://srv.thpatch.net/lang_zh-hans/',
        license=LICENSE,
        authorization='Existing cross-game thpatch authorization reaffirmed 2026-10-31.',
        patch_manifest=dict(path='upstream/lang_zh-hans/patch.js',
                            byte_length=len(patch_data), sha256=sha256(patch_data)),
        file_index=dict(path='upstream/lang_zh-hans/files.js',
                        byte_length=len(file_index_data), sha256=sha256(file_index_data),
                        th095_entries=indexed_count, th095_files=len(records)),
        remote_verification=False,
        verification_note='Local lengths, SHA-256, JSON syntax, PNG structure and indexed CRCs are checked. The local index has not been independently authenticated against the remote server.',
        files=records,
    )
    outputs['source-lock.json'] = encode_utf8_json(lock)
    return outputs, lock


def verify_owned():
    lock_path = SOURCE / 'source-lock.json'
    lock = parse_json(lock_path.read_bytes())
    if lock.get('schema') != 'lilypatch.th095.source.v1':
        raise ValueError('unsupported TH095 source lock')
    records = lock.get('files')
    if not isinstance(records, list) or not records:
        raise ValueError('TH095 source lock has no files')
    expected = {record['owned_path'] for record in records}
    if len(expected) != len(records):
        raise ValueError('duplicate path in TH095 source lock')
    actual = set(regular_files(SOURCE)) - {'source-lock.json'}
    if actual != expected:
        raise ValueError('owned TH095 source inventory differs from source lock')
    for record in records:
        path = SOURCE / record['owned_path']
        data = read_sized_file(path, record['byte_length'])
        if sha256(data) != record['sha256']:
            raise ValueError(f'owned source SHA-256 mismatch: {record["owned_path"]}')
        if record['kind'] == 'static-json':
            if not isinstance(parse_json(data), dict):
                raise ValueError(f'owned text source is not a JSON object: {path.name}')
        elif record['kind'] == 'png':
            if png_metadata(data) != record.get('image'):
                raise ValueError(f'owned PNG metadata mismatch: {path.name}')
        else:
            raise ValueError(f'unsupported owned source kind: {record["kind"]}')
    return dict(files=len(records), text_files=sum(r['kind'] == 'static-json' for r in records),
                images=sum(r['kind'] == 'png' for r in records), verified=True)


def import_upstream():
    work = WORK_ROOT.resolve()
    work.relative_to((ROOT / 'build/th095').resolve())
    outputs, lock = source_records()
    publish_owned_sources(SOURCE, outputs, work=work)
    report = verify_owned()
    report['source_sha256'] = lock['file_index']['sha256']
    report['remote_identity_verified'] = lock['remote_verification']
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


def refresh_index_lock():
    """Refresh index metadata only when the owned source payloads are identical."""
    outputs, updated = source_records()
    lock_path = SOURCE / 'source-lock.json'
    current = parse_json(lock_path.read_bytes())
    if current.get('schema') != 'lilypatch.th095.source.v1' or current.get('remote_verification') is not False:
        raise ValueError('source lock is not in the expected local-only state')

    current_records = {row['path']: row for row in current.get('files', [])}
    updated_records = {row['path']: row for row in updated['files']}
    if set(current_records) != set(updated_records):
        raise ValueError('source inventory changed; refusing index-only lock refresh')
    identity_fields = ('path', 'owned_path', 'kind', 'byte_length', 'sha256', 'image')
    for path, row in current_records.items():
        if any(row.get(field) != updated_records[path].get(field) for field in identity_fields):
            raise ValueError(f'owned source identity changed; refusing index-only lock refresh: {path}')
        owned_path = SOURCE / row['owned_path']
        data = read_sized_file(owned_path, row['byte_length'])
        if sha256(data) != row['sha256']:
            raise ValueError(f'owned source bytes changed; refusing index-only lock refresh: {path}')

    old_index = current.get('file_index', {})
    new_index = updated['file_index']
    if (old_index.get('path') != new_index['path'] or
            old_index.get('th095_entries') not in (0, new_index['th095_entries']) or
            new_index['th095_entries'] != len(updated_records) or
            any('upstream_crc32' not in row for row in updated_records.values())):
        raise ValueError('updated index does not provide a CRC for every unchanged TH095 source file')
    if current.get('patch_manifest') != updated.get('patch_manifest'):
        raise ValueError('patch identity changed; refusing index-only lock refresh')

    payload = outputs['source-lock.json']
    if payload == lock_path.read_bytes():
        print(json.dumps({'lock_updated': False, 'indexed_files': new_index['th095_entries'],
                          'remote_verification': False}, sort_keys=True))
        return
    write_atomic(lock_path, payload)
    print(json.dumps({'lock_updated': True, 'indexed_files': new_index['th095_entries'],
                      'index_sha256': new_index['sha256'], 'remote_verification': False}, sort_keys=True))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('import-upstream', 'refresh-index-lock', 'verify-owned'))
    args = parser.parse_args()
    if args.command == 'import-upstream':
        import_upstream()
    elif args.command == 'refresh-index-lock':
        refresh_index_lock()
    else:
        print(json.dumps(verify_owned(), ensure_ascii=False, sort_keys=True))
