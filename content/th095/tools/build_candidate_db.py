#!/usr/bin/env python3
"""Build the local TH095 base candidate from the locked image and text."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
BUILD_ROOT = ROOT / "build" / "th095"
sys.path.insert(0, str(ROOT / "content" / "tools"))
from base_content_db import BaseContentWriter  # noqa: E402
from locked_file import read_locked_file  # noqa: E402
from image_formats import rgba_png_size  # noqa: E402
from json_objects import (encode_utf8_json, fixed_text_line_pair, is_unicode_literal,
                          parse_utf8_json, text_v1_entries)
from import_upstream import verify_owned  # noqa: E402

CONTRACT = ROOT / "game-adapters/legacy/th095/content-contract-v1.json"
CONTRACT_SHA256 = "8445846DC30C12A0535D29470CEC51FF40888F45C31C7C572A56ADCAA1083D55"
SPELL_ASSET = "lilypatch/th095/spells.json"
SOURCE_LOCK = ROOT / "content" / "th095" / "source" / "source-lock.json"
SOURCE = ROOT / "content" / "th095" / "source"
TARGET_ID = "th095_0102a"
TITLE_ASSET = "lilypatch/th095/hardcoded.json"
MUSIC_PATH = "data/sprt/musiccmt.txt"
TEXT_RESOURCES = (("help.js", "data/sprt/help.txt"), ("missions.js", "data/sprt/mission.msg"))


def load_source_lock() -> dict[str, object]:
    verify_owned()
    document = parse_utf8_json(SOURCE_LOCK.read_bytes())
    if document.get("schema") != "lilypatch.th095.source.v1":
        raise ValueError("unsupported TH095 source lock")
    if not isinstance(document.get("remote_verification"), bool):
        raise ValueError("malformed TH095 source verification status")
    if document.get("file_index", {}).get("th095_entries") != 64:
        raise ValueError("TH095 source index does not cover the locked snapshot")
    return document


def music_payload(comments) -> bytes:
    content = SOURCE.parent
    lock = parse_utf8_json((content / "music-titles-lock.json").read_bytes())
    titles = read_locked_file(content / "music-titles.json", lock["owned_byte_length"],
                              lock["owned_sha256"], uppercase=True)
    comment_bytes = owned_bytes(comments)
    return encode_utf8_json({"titles": parse_utf8_json(titles), "comments": parse_utf8_json(comment_bytes)})


def title_payload(guard) -> bytes:
    content = SOURCE.parent
    lock = parse_utf8_json((content / "window-title-lock.json").read_bytes())
    if (lock["schema"] != "lilypatch.th095.window-title.v1" or lock["target_id"] != TARGET_ID or
            any(lock["original"][key] != guard[key] for key in ("byte_length", "sha256"))):
        raise ValueError("wrong TH095 window title target or guard")
    payload = read_locked_file(content / "hardcoded.json", lock["file"]["byte_length"],
                               lock["file"]["sha256"], uppercase=True)
    entries = text_v1_entries(parse_utf8_json(payload), TARGET_ID, "hardcoded")
    pair = fixed_text_line_pair(entries["window-title"]) if entries and set(entries) == {"window-title"} else None
    if not pair or pair[0] != guard["original"]:
        raise ValueError("TH095 window title JSON differs from the exact original")
    return payload


def owned_bytes(record):
    return read_locked_file(SOURCE / record["owned_path"], record["byte_length"], record["sha256"], uppercase=True)


def spell_payload(source, keys, corrections: Path | None) -> bytes:
    payload = owned_bytes(source)
    translations = parse_utf8_json(payload)
    if set(translations) != set(keys):
        raise ValueError("TH095 spell source differs from the adapter's approved keys")
    if corrections is not None:
        edits = parse_utf8_json(corrections.read_bytes())
        if (not isinstance(edits, dict) or set(edits) != {"target_id", "entries"} or
                edits["target_id"] != TARGET_ID or not isinstance(edits["entries"], dict) or
                edits["entries"].keys() - translations.keys()):
            raise ValueError("invalid TH095 spell correction target or key")
        translations.update(edits["entries"])
        payload = encode_utf8_json(translations)
    if len(payload) > 64 * 1024 or not all(is_unicode_literal(line, 1024) for line in translations.values()):
        raise ValueError("TH095 spell translation exceeds the runtime display contract")
    return payload


def load_images(placements, sources):
    lock = parse_utf8_json((SOURCE.parent / "scene-images-lock.json").read_bytes())
    if (lock["schema"], lock["target"]) != ("lilypatch.th095.scene-images.v1", TARGET_ID):
        raise ValueError("wrong TH095 scene image lock")
    recipes = {row["image"]: row for row in lock["images"]}
    pause = "data/ascii/pause.png"
    paths = {row["image"] for row in placements}
    if (len(paths) != 60 or paths != {p for p, r in sources.items() if r["kind"] == "png"} or
            len(recipes) != len(lock["images"]) or recipes.keys() != paths - {pause}):
        raise ValueError("TH095 image inventory differs from the adapter contract")
    complete = {"data/title/title02.png", "data/title/title04.png", "data/title/title05.png",
                "data/title/title06.png", "data/ascii/ascii.png", "data/front/frontdisp.png"}
    if {p for p, row in recipes.items() if "complete_sha256" in row} != complete:
        raise ValueError("TH095 derived atlas inventory differs from the reviewed composition rules")
    images = []
    for placement in placements:
        path = placement["image"]
        source = sources[path]
        source_size = (source["image"]["width"], source["image"]["height"])
        expected_size = (512, 288) if path == "data/front/frontdisp.png" else (placement["width"], placement["height"])
        if source["owned_path"] != f"images/{path}" or source_size != expected_size:
            raise ValueError(f"TH095 source PNG path or dimensions differ from its import rule: {path}")
        recipe = recipes.get(path)
        if recipe and (any(recipe[key] != value for key, value in placement.items()) or
                       (recipe["source_length"], recipe["source_sha256"]) != (source["byte_length"], source["sha256"])):
            raise ValueError(f"TH095 image recipe differs from the adapter or source lock: {path}")
        if recipe and "complete_sha256" in recipe:
            png = read_locked_file(SOURCE.parent / "complete-images" / path, recipe["complete_length"],
                                   recipe["complete_sha256"], uppercase=True)
        else:
            png = owned_bytes(source)
        if rgba_png_size(png) != (placement["width"], placement["height"]):
            raise ValueError(f"TH095 delivery PNG dimensions differ from the adapter: {path}")
        images.append((path, placement, png))
    return images


def build(output: Path, contract_path: Path = CONTRACT, corrections: Path | None = None) -> dict[str, object]:
    destination = output.resolve()
    destination.relative_to(BUILD_ROOT.resolve())
    destination.parent.mkdir(parents=True, exist_ok=True)

    raw = contract_path.read_bytes()
    if hashlib.sha256(raw).hexdigest().upper() != CONTRACT_SHA256:
        raise ValueError("TH095 adapter content contract differs from the pinned revision")
    contract = parse_utf8_json(raw)
    if contract["schema"] != "lilypatch.th095.content-contract.v1" or contract["target_id"] != TARGET_ID:
        raise ValueError("wrong TH095 content contract")
    source_lock = load_source_lock()
    sources = {row["path"]: row for row in source_lock["files"]}
    images = load_images(contract["images"], sources)
    owned_corrections = SOURCE.parent / "spell-corrections.json"
    if corrections is None and owned_corrections.exists():
        corrections = owned_corrections
    spell_bytes = spell_payload(sources["spells.js"], contract["spell_keys"], corrections)
    guards = contract["text_guards"]
    texts = [(path, owned_bytes(sources[name])) for name, path in TEXT_RESOURCES]
    texts.append((MUSIC_PATH, music_payload(sources["musiccmt.js"])))
    guarded_texts = [(path, payload, guards[path]["byte_length"], guards[path]["sha256"])
                     for path, payload in [*texts, (TITLE_ASSET, title_payload(guards[TITLE_ASSET]))]]
    target = contract["executable"]

    manifest = {
        "schema_version": 4,
        "game_id": "th095",
        "content_version": "0.0.11",
        "minimum_launcher_version": "0.2.3",
        "database_schema_version": 2,
    }
    target_row = (
        TARGET_ID,
        target["file_name"],
        bytes.fromhex(target["sha256"]),
        32,
        "thdat",
        "suspended-injection",
        1,
    )
    metadata = [
        ("schema_version", "2"),
        ("content_version", manifest["content_version"]),
        ("minimum_launcher_version", manifest["minimum_launcher_version"]),
    ]
    with tempfile.TemporaryDirectory(prefix="th095-db-", dir=destination.parent) as temporary:
        candidate = Path(temporary) / "candidate.db"
        with closing(sqlite3.connect(candidate)) as database, database:
            writer = BaseContentWriter(database, metadata, target_row)
            for path, image, png in images:
                writer.add_resource(path, png, "PNG")
                writer.add_image_guard(path, bytes.fromhex(image["pixel_sha256"]), image["pixel_length"],
                                       image["width"], image["height"], image["format"])
            for path, text, original_length, original_digest in guarded_texts:
                writer.add_resource(path, text, "UTF-8")
                writer.add_guard(path, bytes.fromhex(original_digest), original_length)
            writer.add_resource(SPELL_ASSET, spell_bytes, "UTF-8")
            writer.check_integrity()

            for path, image, png in images:
                row = database.execute(
                    "SELECT b.payload, g.original_byte_length, lower(hex(g.original_sha256)), "
                    "g.source_width, g.source_height, g.source_format "
                    "FROM resource_override r JOIN blob b ON b.sha256=r.blob_sha256 "
                    "JOIN image_guard g ON g.target_id=r.target_id AND g.resource_path=r.resource_path "
                    "WHERE r.target_id=? AND r.resource_path=?",
                    (TARGET_ID, path),
                ).fetchone()
                if row != (png, image["pixel_length"], image["pixel_sha256"].lower(), image["width"],
                           image["height"], image["format"]):
                    raise ValueError(f"{path} image DB round-trip differs from the lock")
            for path, text, original_length, original_digest in guarded_texts:
                text_row = database.execute(
                    "SELECT b.payload, g.original_byte_length, lower(hex(g.original_sha256)) "
                    "FROM resource_override r JOIN blob b ON b.sha256=r.blob_sha256 "
                    "JOIN resource_guard g ON g.target_id=r.target_id AND g.resource_path=r.resource_path "
                    "WHERE r.target_id=? AND r.resource_path=?",
                    (TARGET_ID, path),
                ).fetchone()
                if text_row != (text, original_length, original_digest.lower()):
                    raise ValueError(f"{path} DB round-trip differs from source/profile locks")
            spell_row = database.execute(
                "SELECT b.payload FROM resource_override r JOIN blob b ON b.sha256=r.blob_sha256 "
                "WHERE r.target_id=? AND r.resource_path=?",
                (TARGET_ID, SPELL_ASSET),
            ).fetchone()
            if spell_row != (spell_bytes,):
                raise ValueError("TH095 spell base asset differs from its locked source")
        os.replace(candidate, destination)

    pause_path, pause, pause_png = images[0]
    return {
        "output": str(destination),
        "target_id": TARGET_ID,
        "resource_path": pause_path,
        "image_count": len(images),
        "text_resource_paths": [path for path, *_ in texts],
        "adapter_asset_paths": [SPELL_ASSET, TITLE_ASSET],
        "blob_byte_length": len(pause_png),
        "blob_sha256": hashlib.sha256(pause_png).hexdigest().upper(),
        "archive_byte_length": pause["archive_length"],
        "archive_sha256": pause["archive_sha256"],
        "signed": False,
        "publishable": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--contract", type=Path, default=CONTRACT, help="reviewed TH095 adapter contract")
    parser.add_argument("--spell-corrections", type=Path, help="owned UTF-8 translation edits for approved spell keys")
    args = parser.parse_args()
    print(json.dumps(build(args.output, args.contract, args.spell_corrections), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
