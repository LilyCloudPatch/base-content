-- LilyPatch content package schema v2.
--
-- This extends v1 with the mandatory original-resource guards and package
-- relations required by independently installed optional feature packages.

PRAGMA foreign_keys = ON;

CREATE TABLE metadata (
    key TEXT PRIMARY KEY NOT NULL,
    value TEXT NOT NULL
);

CREATE TABLE target (
    target_id TEXT PRIMARY KEY NOT NULL,
    executable_name TEXT NOT NULL,
    executable_sha256 BLOB NOT NULL CHECK(length(executable_sha256) = 32),
    architecture INTEGER NOT NULL CHECK(architecture IN (32, 64)),
    archive_format TEXT NOT NULL,
    launch_mode TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1))
);

CREATE TABLE blob (
    sha256 BLOB PRIMARY KEY NOT NULL CHECK(length(sha256) = 32),
    byte_length INTEGER NOT NULL CHECK(byte_length >= 0),
    compression TEXT NOT NULL DEFAULT 'none' CHECK(compression IN ('none')),
    payload BLOB NOT NULL,
    CHECK(length(payload) = byte_length)
);

CREATE TABLE resource_override (
    target_id TEXT NOT NULL REFERENCES target(target_id) ON DELETE CASCADE,
    resource_path TEXT NOT NULL COLLATE BINARY,
    blob_sha256 BLOB NOT NULL REFERENCES blob(sha256),
    source_encoding TEXT NOT NULL,
    PRIMARY KEY(target_id, resource_path)
);

CREATE INDEX resource_override_lookup
    ON resource_override(target_id, resource_path);

CREATE TABLE resource_guard (
    target_id TEXT NOT NULL,
    resource_path TEXT NOT NULL COLLATE BINARY,
    original_sha256 BLOB NOT NULL CHECK(length(original_sha256) = 32),
    original_byte_length INTEGER NOT NULL CHECK(original_byte_length >= 0),
    PRIMARY KEY(target_id, resource_path),
    FOREIGN KEY(target_id, resource_path)
        REFERENCES resource_override(target_id, resource_path) ON DELETE CASCADE
);

-- ANM-backed images are decoded by the game from an in-memory THTX pixel
-- buffer rather than by resolving a PNG archive entry.  The adapter therefore
-- matches the already-resolved source pixels before asking D3DX to decode the
-- replacement PNG into the same destination surface.  One logical PNG can
-- have multiple guards for its resolution-specific source textures.
CREATE TABLE image_guard (
    target_id TEXT NOT NULL,
    resource_path TEXT NOT NULL COLLATE BINARY,
    original_sha256 BLOB NOT NULL CHECK(length(original_sha256) = 32),
    original_byte_length INTEGER NOT NULL CHECK(original_byte_length > 0),
    source_width INTEGER NOT NULL CHECK(source_width > 0 AND source_width <= 16384),
    source_height INTEGER NOT NULL CHECK(source_height > 0 AND source_height <= 16384),
    source_format INTEGER NOT NULL CHECK(source_format IN (1, 3, 5, 7)),
    PRIMARY KEY(target_id, resource_path, original_sha256),
    FOREIGN KEY(target_id, resource_path)
        REFERENCES resource_override(target_id, resource_path) ON DELETE CASCADE
);

CREATE INDEX image_guard_source_lookup
    ON image_guard(target_id, original_sha256, original_byte_length, source_width, source_height);

CREATE TABLE package_dependency (
    package_id TEXT NOT NULL,
    dependency_id TEXT NOT NULL,
    PRIMARY KEY(package_id, dependency_id)
);

CREATE TABLE package_conflict (
    package_id TEXT NOT NULL,
    conflicting_package_id TEXT NOT NULL,
    PRIMARY KEY(package_id, conflicting_package_id)
);

-- Optional packages are physically one SQLite file. The proof signs the
-- canonical semantic manifest (targets, mappings, guards and Blob hashes),
-- never the mutable SQLite page layout. Base content DBs leave this table
-- empty; optional package discovery requires exactly the content-v1 row.
CREATE TABLE package_proof (
    proof_id TEXT PRIMARY KEY NOT NULL CHECK(proof_id = 'content-v1'),
    manifest BLOB NOT NULL CHECK(length(manifest) BETWEEN 1 AND 65536),
    signature BLOB NOT NULL CHECK(length(signature) = 64)
);
