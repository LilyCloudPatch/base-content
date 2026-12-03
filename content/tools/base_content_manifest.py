"""Validate staged local manifests and build with the common base content writer."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile

from base_content_db import BaseContentWriter
from locked_file import read_locked_file
from package_source import safe_file


class BaseContentManifest:
    def __init__(self, work, manifest, target_id):
        self.work = work
        self.manifest = manifest
        self.target_id = target_id
        self.objects = {}
        self.paths = {}
        self.overrides = []

    def stage_object(self, path, payload):
        destination = safe_file(self.work, path)
        digest = hashlib.sha256(payload).hexdigest()
        if self.paths.setdefault(path.lower(), digest) != digest:
            raise ValueError(f"conflicting content at object path: {path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
        self.objects.setdefault(digest, dict(sha256=digest, byte_length=len(payload), path=path))
        return digest

    def add_override(self, resource_path, digest, encoding, *, guard=None, image_guards=None):
        row = dict(target_id=self.target_id, resource_path=resource_path,
                   blob_sha256=digest, source_encoding=encoding)
        if guard is not None:
            row['resource_guard'] = guard
        if image_guards is not None:
            row['image_guards'] = image_guards
        self.overrides.append(row)

    def assemble(self, tool, output):
        manifest = dict(self.manifest, objects=list(self.objects.values()), resource_overrides=self.overrides)
        source = safe_file(self.work, 'manifest.json')
        source.write_bytes((json.dumps(manifest, indent=2) + '\n').encode('utf-8'))
        subprocess.run([str(tool), 'validate-base-manifest', str(source), manifest['game_id']], check=True)
        if manifest['database_schema_version'] != 2 or len(manifest['targets']) != 1:
            raise ValueError('local source builder requires content schema 2 and one target')
        identity = manifest['targets'][0]
        target = (identity['target_id'], identity['executable_name'], bytes.fromhex(identity['executable_sha256']),
                  identity['architecture'], identity['archive_format'], identity['launch_mode'], identity['enabled'])
        metadata = [('schema_version', str(manifest['database_schema_version'])),
                    ('content_version', manifest['content_version']),
                    ('minimum_launcher_version', manifest['minimum_launcher_version'])]
        if output.exists() or output.is_symlink():
            info = output.lstat()
            if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('unsafe local base DB destination')
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='base-content-', dir=output.parent) as tmp:
            candidate = Path(tmp) / 'candidate.db'
            with closing(sqlite3.connect(candidate)) as db, db:
                writer = BaseContentWriter(db, metadata, target)
                for item in manifest['objects']:
                    payload = read_locked_file(safe_file(self.work, item['path']), item['byte_length'], item['sha256'])
                    writer.add_blob(bytes.fromhex(item['sha256']), payload)
                for entry in manifest['resource_overrides']:
                    path = entry['resource_path']
                    writer.add_override(path, bytes.fromhex(entry['blob_sha256']), entry['source_encoding'])
                    if guard := entry.get('resource_guard'):
                        writer.add_guard(path, bytes.fromhex(guard['original_sha256']), guard['original_byte_length'])
                    for guard in entry.get('image_guards', ()):
                        writer.add_image_guard(path, bytes.fromhex(guard['original_sha256']), guard['original_byte_length'],
                                               guard['source_width'], guard['source_height'], guard['source_format'])
                writer.check_integrity()
            os.replace(candidate, output)
