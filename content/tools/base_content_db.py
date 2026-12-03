"""Write validated local source rows to the shared base content schema."""
import argparse
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from json_objects import unique_json_object

SCHEMA = Path(__file__).resolve().parents[2] / 'patch-core/schema/content-package-v2.sql'


class BaseContentWriter:
    def __init__(self, db, metadata, target):
        self.db = db
        self.target_id = target[0]
        db.executescript(SCHEMA.read_text(encoding='utf-8'))
        db.executemany("INSERT INTO metadata VALUES (?,?)", metadata)
        db.execute("INSERT INTO target VALUES (?,?,?,?,?,?,?)", target)

    def add_resource(self, path, payload, encoding, *, digest=None):
        if digest is None:
            digest = hashlib.sha256(payload).digest()
        self.add_blob(digest, payload)
        self.add_override(path, digest, encoding)

    def add_blob(self, digest, payload):
        self.db.execute("INSERT OR IGNORE INTO blob VALUES (?,?,'none',?)", (digest, len(payload), payload))

    def add_override(self, path, digest, encoding):
        self.db.execute("INSERT INTO resource_override VALUES (?,?,?,?)", (self.target_id, path, digest, encoding))

    def add_guard(self, path, digest, length):
        self.db.execute("INSERT INTO resource_guard VALUES (?,?,?,?)", (self.target_id, path, digest, length))

    def add_image_guard(self, path, digest, length, width, height, native_format):
        self.db.execute("INSERT INTO image_guard VALUES (?,?,?,?,?,?,?)",
                        (self.target_id, path, digest, length, width, height, native_format))

    def check_integrity(self):
        if (self.db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or
                self.db.execute("PRAGMA foreign_key_check").fetchall()):
            raise ValueError("generated base DB integrity or foreign-key check failed")


def write_plan(plan_path, output):
    """Consume a locally staged plan from a source importer using another language."""
    plan = json.loads(plan_path.read_text(encoding='utf-8'), object_pairs_hook=unique_json_object)
    target = list(plan['target'])
    target[2] = bytes.fromhex(target[2])
    # The calling importer stages and independently verifies the candidate
    # before replacing an existing DB. Claim this temporary path exclusively.
    with output.open('xb'):
        pass
    try:
        with closing(sqlite3.connect(output)) as db, db:
            writer = BaseContentWriter(db, plan['metadata'].items(), target)
            for row in plan['resources']:
                payload = base64.b64decode(row['payload'], validate=True)
                digest = hashlib.sha256(payload).digest()
                if len(payload) != row['length'] or digest != bytes.fromhex(row['sha256']):
                    raise ValueError(f"staged base payload differs from validation: {row['path']}")
                writer.add_resource(row['path'], payload, row['encoding'], digest=digest)
            for path, digest, length in plan['resource_guards']:
                writer.add_guard(path, bytes.fromhex(digest), length)
            for path, digest, length, width, height, native_format in plan['image_guards']:
                writer.add_image_guard(path, bytes.fromhex(digest), length, width, height, native_format)
            writer.check_integrity()
    except BaseException:
        output.unlink()
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    write_plan(args.plan, args.output)
