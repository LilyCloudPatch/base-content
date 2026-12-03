"""Read-only SDB bootstrap from approved resources and source-only DB construction.

This tool never compiles MSG, extracts executable code, reads DAT during a
normal build, or creates optional packages. Game format terminals stay in the
adapter/content project. Python's SQLite API accepts Unicode Windows paths.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from json_objects import parse_utf8_json

from anm_v8 import PIXEL_BYTES
from base_content_db import BaseContentWriter
from image_formats import rgba_png_size
from locked_file import read_locked_asset, relative_source_files
SOURCE_SCHEMA = "lilypatch.content-source.v1"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def load_json(path: Path) -> dict:
    return parse_utf8_json(path.read_bytes())


def exact_keys(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise ValueError(f"unexpected {label} fields")


def safe_resource(path: str, *, base_asset: bool = False) -> str:
    if (not isinstance(path, str) or len(path) >= 260 or
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", path) or
            any(part in ("", ".", "..") for part in path.split("/")) or
            path.lower() == "source-manifest.json" or
            (Path(path).suffix.lower() not in (".msg", ".png", ".txt") and
             not (base_asset and path.startswith('lilypatch/') and Path(path).suffix in ('', '.json')))):
        raise ValueError(f"unsafe or unsupported resource path: {path!r}")
    return path


def load_lock(path: Path) -> dict:
    lock = load_json(path)
    exact_keys(lock, "schema game_id target_id executable sdb provenance", "import lock")
    if lock["schema"] != "lilypatch.sdb-import-lock.v1":
        raise ValueError("unsupported import lock schema")
    if (not re.fullmatch(r"th[0-9]+", lock["game_id"]) or
            not re.fullmatch(r"th[0-9]+_[a-z0-9]+", lock["target_id"])):
        raise ValueError("invalid game/target id")
    exe, sdb = lock["executable"], lock["sdb"]
    exact_keys(exe, "file_name architecture sha256", "executable")
    exact_keys(sdb, "file_name byte_length sha256 resource_count total_blob_bytes", "SDB")
    if exe["file_name"] != lock["game_id"] + ".exe" or exe["architecture"] not in (32, 64):
        raise ValueError("invalid executable identity")
    for value in (exe["sha256"], sdb["sha256"]):
        if not re.fullmatch(r"[0-9A-F]{64}", value):
            raise ValueError("invalid identity SHA-256")
    for key in ("byte_length", "resource_count", "total_blob_bytes"):
        if type(sdb[key]) is not int or sdb[key] <= 0:
            raise ValueError("invalid SDB count or size")
    if not isinstance(lock["provenance"], str) or not lock["provenance"]:
        raise ValueError("missing provenance")
    return lock


def bootstrap(sdb: Path, destination: Path, approved_manifest: Path, *, lock: dict | None = None) -> dict:
    """Recreate the approved snapshot in a new directory from matching SDB resources."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("source destination already exists; refusing merge/overwrite")
    raw_manifest = approved_manifest.read_bytes()
    manifest = parse_utf8_json(raw_manifest)
    if lock is None:
        origin = th14_source_origin(manifest)
        total_bytes = origin["total_bytes"]
    else:
        origin = _locked_source_origin(lock, manifest)
        total_bytes = origin["total_blob_bytes"]
    entries = manifest["resources"]
    count = origin["resource_count"]
    case_sensitive = lock is not None
    expected = _source_index(entries, count, total_bytes, case_sensitive=case_sensitive)

    destination = destination.absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sdb-bootstrap-", dir=destination.parent) as temporary:
        stage = Path(temporary)
        snapshot = stage / "source.sdb"
        pending = stage / "source"
        pending.mkdir()
        # Back up through SQLite so committed WAL pages belong to the same
        # read-only snapshot as the main database.
        with closing(sqlite3.connect(sdb.absolute().as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(snapshot)) as backup:
                source.backup(backup)
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            _export_sdb_resources(connection, pending, expected, case_sensitive=case_sensitive)
        (pending / "source-manifest.json").write_bytes(raw_manifest)
        verify_source_entries(pending, entries, count, total_bytes, case_sensitive=case_sensitive)
        if destination.exists() or destination.is_symlink():
            raise ValueError("source destination already exists; refusing merge/overwrite")
        pending.rename(destination)
    return manifest


def _export_sdb_resources(connection, destination, expected, *, case_sensitive):
    connection.execute("PRAGMA trusted_schema = OFF")
    selected = {}
    for name, declared, size in connection.execute(
        "SELECT filename,len,CASE WHEN typeof(data)='blob' THEN length(data) END FROM file_table"
    ):
        key = name.lower() if isinstance(name, str) else None
        if key not in expected:
            continue
        item, _ = expected[key]
        safe_resource(name)
        if key in selected or (case_sensitive and name != item["resource_path"]):
            raise ValueError(f"ambiguous or noncanonical SDB resource path: {name}")
        if type(declared) is not int or declared != item["bytes"] or size != item["bytes"]:
            raise ValueError(f"SDB resource length mismatch: {name}")
        selected[key] = name

    for key, (item, sha256) in expected.items():
        path = item["resource_path"]
        if key not in selected:
            raise ValueError(f"missing SDB resource: {path}")
        blob, = connection.execute(
            "SELECT data FROM file_table WHERE filename COLLATE BINARY = ?", (selected[key],)
        ).fetchone()
        if not isinstance(blob, bytes) or len(blob) != item["bytes"] or digest(blob) != sha256:
            raise ValueError(f"SDB resource SHA-256 mismatch: {path}")
        output = destination / path
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(blob)


def load_source_manifest(source: Path) -> dict:
    manifest = source / "source-manifest.json"
    if source.is_symlink() or manifest.is_symlink():
        raise ValueError("source and manifest must not be symbolic links")
    return load_json(manifest)


def _source_index(entries, expected_count: int, expected_bytes: int, *, case_sensitive: bool):
    if (type(expected_count) is not int or expected_count <= 0 or
            not isinstance(entries, list) or len(entries) != expected_count):
        raise ValueError("source resource count mismatch")
    if type(expected_bytes) is not int or expected_bytes <= 0:
        raise ValueError("invalid source total size")

    indexed = {}
    total = 0
    for item in entries:
        exact_keys(item, "resource_path file bytes sha256 source_encoding", "source resource")
        name = safe_resource(item["resource_path"])
        canonical = name.lower()
        if item["file"] != name or canonical in indexed:
            raise ValueError("noncanonical or duplicate source mapping")
        length, sha256 = item["bytes"], item["sha256"]
        if not case_sensitive and isinstance(sha256, str):
            sha256 = sha256.upper()
        encoding_name = name if case_sensitive else canonical
        if (type(length) is not int or not 0 < length <= 64 * 1024 * 1024 or
                not isinstance(sha256, str) or not re.fullmatch(r"[0-9A-F]{64}", sha256) or
                item["source_encoding"] != ("cp936" if encoding_name.endswith(".msg") else "binary")):
            raise ValueError(f"source Blob hash, size or encoding mismatch: {name}")
        indexed[canonical] = (item, sha256)
        total += length
    if total != expected_bytes:
        raise ValueError("source has an unexpected total size")
    return indexed


def verify_source_entries(source: Path, entries, expected_count: int, expected_bytes: int, *,
                          case_sensitive: bool = True) -> list[tuple[dict, bytes]]:
    """Verify an owned snapshot after the caller has checked its manifest envelope."""
    expected = _source_index(entries, expected_count, expected_bytes, case_sensitive=case_sensitive)
    verified, files = [], {"source-manifest.json"}
    for canonical, (item, sha256) in expected.items():
        name = item["resource_path"]
        files.add(name if case_sensitive else canonical)
        path = source / name
        if any(part.is_symlink() for part in (path, *path.parents)):
            raise ValueError("source resource path contains a symbolic link")
        try:
            blob = read_locked_asset(path, {"byte_length": item["bytes"], "sha256": sha256})
        except (FileNotFoundError, NotADirectoryError, ValueError) as error:
            raise ValueError(f"source Blob hash, size or encoding mismatch: {name}") from error
        verified.append((item, blob))

    actual = relative_source_files(source)
    if not case_sensitive:
        actual = [name.lower() for name in actual]
    if len(actual) != len(files) or set(actual) != files:
        raise ValueError("source has unlisted/missing files")
    return verified


def th14_source_origin(manifest: dict) -> dict:
    exact_keys(manifest, "schema origin resources", "TH14 source manifest")
    if manifest["schema"] != "lilypatch.th14.source.v1":
        raise ValueError("unsupported TH14 source manifest schema")
    origin = manifest["origin"]
    exact_keys(origin, "bootstrap_source source_file_name source_sha256 resource_count total_bytes", "TH14 source origin")
    return origin


def _locked_source_origin(lock: dict, manifest: dict) -> dict:
    exact_keys(manifest, "schema game_id target_id origin resources", "source manifest")
    # These fields describe the recorded provenance of the approved manifest.
    origin = lock["sdb"]
    if (manifest["schema"] != SOURCE_SCHEMA or manifest["game_id"] != lock["game_id"] or
            manifest["target_id"] != lock["target_id"] or manifest["origin"] != origin):
        raise ValueError("source manifest does not match the import lock")
    return origin


def verify(lock: dict, source: Path) -> tuple[dict, list[tuple[dict, bytes]]]:
    manifest = load_source_manifest(source)
    origin = _locked_source_origin(lock, manifest)
    verified = verify_source_entries(source, manifest["resources"], origin["resource_count"], origin["total_blob_bytes"])
    return manifest, verified


def validate_image_guards(lock: dict, resources: list, guards: dict):
    exact_keys(guards, 'schema game_id target_id game_archive_file game_archive_sha256 resources direct_resources', 'image guards')
    if (guards['schema'] != 'lilypatch.image-guards.v1' or guards['game_id'] != lock['game_id'] or
            guards['target_id'] != lock['target_id'] or guards['game_archive_file'] != lock['game_id'] + '.dat' or
            not re.fullmatch('[0-9A-F]{64}', guards['game_archive_sha256'])):
        raise ValueError('image guard identity mismatch')
    validate_image_guard_rows(resources, guards['resources'], guards['direct_resources'], with_crop=True)


def validate_image_guard_rows(resources, embedded, standalone, *, with_crop):
    pngs = {item['resource_path'].lower(): blob for item, blob in resources
            if item['resource_path'].lower().endswith('.png') and item['source_encoding'].lower() == 'binary'}
    if not isinstance(embedded, list) or not embedded or not isinstance(standalone, list):
        raise ValueError('invalid image guard lists')
    seen, embedded_paths, direct_paths, archives = set(), set(), set(), {}
    common_fields = 'resource_path original_sha256 original_bytes width height'
    rows = [(False, row) for row in embedded] + [(True, row) for row in standalone]
    for direct, row in rows:
        fields = common_fields
        if not direct:
            fields += ' source_archive source_archive_sha256 thtx_format'
            if with_crop:
                fields += ' x y'
        exact_keys(row, fields, 'image guard row')
        path = safe_resource(row['resource_path'])
        if (path != path.lower() or path not in pngs or not isinstance(row['original_sha256'], str) or
                not re.fullmatch('[0-9A-F]{64}', row['original_sha256'])):
            raise ValueError('invalid image guard mapping or hash')
        key = (path, row['original_sha256'])
        if key in seen or path in direct_paths:
            raise ValueError('duplicate image guard')
        seen.add(key)
        if (type(row['original_bytes']) is not int or not 0 < row['original_bytes'] <= 64 * 1024 * 1024 or
                any(type(row[k]) is not int or not 0 < row[k] <= 16384 for k in ('width', 'height'))):
            raise ValueError('invalid image guard geometry or size')
        png = pngs[path]
        if direct:
            if path in embedded_paths:
                raise ValueError('standalone PNG also has an embedded image guard')
            direct_paths.add(path)
            if rgba_png_size(png) != (row['width'], row['height']):
                raise ValueError('direct PNG dimensions changed')
            continue

        embedded_paths.add(path)
        if len(png) < 24 or png[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
            raise ValueError('invalid guarded PNG header')
        pw, ph = int.from_bytes(png[16:20], 'big'), int.from_bytes(png[20:24], 'big')
        if not 0 < pw <= 16384 or not 0 < ph <= 16384:
            raise ValueError('invalid PNG dimensions')
        archive, archive_hash = row['source_archive'], row['source_archive_sha256']
        if (not isinstance(archive, str) or not re.fullmatch(r'[a-z0-9][a-z0-9._-]*\.anm', archive) or
                not isinstance(archive_hash, str) or not re.fullmatch('[0-9A-F]{64}', archive_hash) or
                archives.setdefault(archive, archive_hash) != archive_hash):
            raise ValueError('invalid or inconsistent ANM identity')
        x, y = (row['x'], row['y']) if with_crop else (0, 0)
        fmt = row['thtx_format']
        if (type(fmt) is not int or fmt not in PIXEL_BYTES or
                row['original_bytes'] != row['width'] * row['height'] * PIXEL_BYTES[fmt] or
                type(x) is not int or type(y) is not int or x < 0 or y < 0 or
                x + row['width'] > pw or y + row['height'] > ph):
            raise ValueError('invalid THTX geometry or PNG crop')
    if set(pngs) != embedded_paths | direct_paths:
        raise ValueError('image guards do not cover every source PNG')


def build(lock: dict, source: Path, output: Path, image_guards: dict | None = None,
          derived_resources: list | None = None, compiled_resources: list | None = None,
          base_asset_guards: list | None = None, *, omit_legacy_text_assets=False,
          minimum_launcher_version='0.1.0', archive_text_resources=None) -> dict:
    _, resources = verify(lock, source)
    if image_guards is not None:
        validate_image_guards(lock, resources, image_guards)
    # Editable UTF-8 sources are compiled by their game terminal. Preserve the
    # hash-locked bootstrap tree, and replace only an explicitly identified,
    # already verified text mapping within the same atomic DB transaction.
    indexes = {item['resource_path'].lower(): n for n, (item, _) in enumerate(resources)}
    archive_guards = {}
    archive_assets = []
    retired = set()
    for item, blob in archive_text_resources or []:
        exact_keys(item, 'resource_path source_encoding sha256 imported_resource_path imported_sha256 original_sha256 original_bytes', 'archive text resource')
        original_path = safe_resource(item['imported_resource_path'])
        path = item['resource_path']
        if (not re.fullmatch(r'data/(?:st0[1-7][a-f]|e[0-1][0-9])\.msg|data/musiccmt\.txt', original_path) or
                original_path not in indexes or original_path in retired or path != original_path+'.json' or
                resources[indexes[original_path]][0]['sha256'] != item['imported_sha256'] or
                item['source_encoding'] != 'UTF-8' or not 0<len(blob)<=1024*1024 or digest(blob)!=item['sha256'] or
                type(item['original_bytes']) is not int or not 0<item['original_bytes']<=64*1024*1024 or
                not re.fullmatch('[0-9A-F]{64}',item['original_sha256'])):
            raise ValueError('invalid archive text replacement/binding/guard')
        blob.decode('utf-8')
        retired.add(original_path)
        archive_guards[path] = (item['original_sha256'],item['original_bytes'])
        archive_assets.append((item,blob))
    compiled_names = set()
    for item, blob in compiled_resources or []:
        exact_keys(item, 'resource_path source_encoding sha256 imported_sha256', 'compiled resource')
        path = safe_resource(item['resource_path'])
        if (path != path.lower() or path not in indexes or path in compiled_names or
                not path.endswith(('.txt', '.msg')) or item['source_encoding'] != 'cp936' or
                not 0 < len(blob) <= 64*1024*1024 or digest(blob) != item['sha256'] or
                resources[indexes[path]][0]['sha256'] != item['imported_sha256']):
            raise ValueError('invalid compiled resource or imported-source binding')
        compiled_names.add(path)
        resources[indexes[path]] = (item, blob)
    if omit_legacy_text_assets:
        legacy = {'nonstd.txt', 'spellcard.txt'}
        if not legacy <= indexes.keys():
            raise ValueError('legacy text retirement requires both verified snapshot assets')
        resources = [(item, blob) for item, blob in resources if item['resource_path'].lower() not in legacy]
    resources = [(item,blob) for item,blob in resources if item['resource_path'] not in retired] + archive_assets
    names = {item['resource_path'].lower() for item, _ in resources}
    derived_names = set()
    for item, blob in derived_resources or []:
        exact_keys(item, 'resource_path source_encoding sha256', 'derived resource')
        path = safe_resource(item['resource_path'], base_asset=True)
        if (not path.startswith('lilypatch/') or path != path.lower() or path in names or
                item['source_encoding'] not in ('binary', 'UTF-8') or not 0 < len(blob) <= 64*1024*1024 or
                digest(blob) != item['sha256']):
            raise ValueError('invalid derived resource')
        if item['source_encoding'] == 'UTF-8':
            blob.decode('utf-8')
        names.add(path)
        derived_names.add(path)
        resources.append((item, blob))
    guarded = dict(archive_guards)
    for row in base_asset_guards or []:
        exact_keys(row, 'resource_path original_sha256 original_bytes', 'base asset guard')
        path = safe_resource(row['resource_path'], base_asset=True)
        if (path not in derived_names or path in guarded or path != path.lower() or
                type(row['original_bytes']) is not int or not 0 < row['original_bytes'] <= 65536 or
                not isinstance(row['original_sha256'], str) or len(row['original_sha256']) != 64 or
                len(bytes.fromhex(row['original_sha256'])) != 32):
            raise ValueError('invalid base asset guard or mapping')
        guarded[path] = (row['original_sha256'].upper(), row['original_bytes'])
    # Never let build output become a source input or overwrite the bootstrap lock.
    output = output.resolve()
    if output.suffix != ".db" or source.resolve() in (output, *output.parents):
        raise ValueError("output must be a DB outside the source directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=output.name + ".pending-", dir=output.parent)
    os.close(fd)
    pending = Path(temporary)
    try:
        with closing(sqlite3.connect(pending)) as connection:
            metadata = [
                ("format_name", "lilypatch-content.db"), ("schema_version", "2"),
                ("content_version", lock["target_id"] + "-source-baseline"),
                ("minimum_launcher_version", minimum_launcher_version)]
            exe = lock["executable"]
            target = (lock["target_id"], exe["file_name"], bytes.fromhex(exe["sha256"]),
                      exe["architecture"], "thdat", "suspended-injection", 1)
            writer = BaseContentWriter(connection, metadata, target)
            for item, blob in resources:
                writer.add_resource(item["resource_path"].lower(), blob, item["source_encoding"],
                                    digest=bytes.fromhex(item["sha256"]))
            if image_guards is not None:
                for row in image_guards['resources']:
                    writer.add_image_guard(row['resource_path'], bytes.fromhex(row['original_sha256']),
                        row['original_bytes'], row['width'], row['height'], row['thtx_format'])
                for row in image_guards['direct_resources']:
                    writer.add_guard(row['resource_path'], bytes.fromhex(row['original_sha256']), row['original_bytes'])
            for path, (original_hash, original_length) in guarded.items():
                writer.add_guard(path, bytes.fromhex(original_hash), original_length)
            writer.check_integrity()
            connection.commit()
        # Reopen the committed file and verify every stored byte and mapping.
        with closing(sqlite3.connect(pending.as_uri() + "?mode=ro", uri=True)) as connection:
            rows = connection.execute("SELECT resource_path,source_encoding,payload FROM resource_override "
                                      "JOIN blob ON blob_sha256=sha256 ORDER BY resource_path").fetchall()
            expected = sorted((item["resource_path"].lower(), item["source_encoding"], blob)
                              for item, blob in resources)
            if rows != expected:
                raise ValueError("generated DB byte-level readback failed")
            if image_guards is not None:
                actual = connection.execute('SELECT resource_path,hex(original_sha256),original_byte_length,source_width,source_height,source_format FROM image_guard ORDER BY resource_path,original_sha256').fetchall()
                expected = sorted((r['resource_path'],r['original_sha256'],r['original_bytes'],r['width'],r['height'],r['thtx_format']) for r in image_guards['resources'])
                if actual != expected:
                    raise ValueError('generated DB image guard readback failed')
            direct = connection.execute('SELECT resource_path,hex(original_sha256),original_byte_length FROM resource_guard ORDER BY resource_path').fetchall()
            expected_direct = [(path, hash_value, length) for path, (hash_value, length) in guarded.items()]
            expected_direct += [(r['resource_path'],r['original_sha256'],r['original_bytes']) for r in (image_guards or {}).get('direct_resources', [])]
            if direct != sorted(expected_direct):
                raise ValueError('generated DB resource guard readback failed')
        with pending.open("r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(pending, output)
        return {"database": str(output), "resources": len(resources), "sha256": digest(output.read_bytes())}
    finally:
        pending.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("bootstrap", "verify", "build"))
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--lock", type=Path)
    identity.add_argument("--game", choices=("th14", "th15"), help="Use the game's checked-in bootstrap manifest")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--sdb", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument('--image-guards', type=Path)
    args = parser.parse_args()
    if args.game:
        if args.operation != "bootstrap":
            parser.error("--game selects the bootstrap manifest; verify and build require --lock")
        content_dir = Path(__file__).resolve().parents[1] / args.game
        lock = load_lock(content_dir / "import-lock.json") if args.game == "th15" else None
    else:
        content_dir = args.lock.parent
        lock = load_lock(args.lock)
    if args.operation == "bootstrap":
        if args.sdb is None:
            parser.error("bootstrap requires --sdb")
        try:
            result = bootstrap(args.sdb, args.source, content_dir / "source/source-manifest.json", lock=lock)
        except (ValueError, OSError, sqlite3.DatabaseError) as error:
            parser.error(str(error))
        print(f"Bootstrapped {len(result['resources'])} approved resources from the SDB.")
    elif args.operation == "verify":
        _, resources = verify(lock, args.source)
        print(f"Verified {len(resources)} resources ({sum(len(blob) for _, blob in resources)} bytes).")
    else:
        if args.output is None:
            parser.error("build requires --output")
        print(json.dumps(build(lock, args.source, args.output,
                               load_json(args.image_guards) if args.image_guards else None), ensure_ascii=False))


if __name__ == "__main__":
    main()
