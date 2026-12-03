"""Compile selected TH08 music-room fields; no DB/runtime authorization is added."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "content/tools"))
from content_source import load_json
from atomic_file import write_staged_outputs
from cpp_profile import sha256_byte_list
from locked_file import read_locked_asset


@dataclass(frozen=True)
class MusicField:
    track: str
    field: str
    line: int
    offset: int
    data: bytes


@dataclass(frozen=True)
class MusicTrack:
    path: str
    fields: tuple


def parse_music(data):
    # The original skips CR/LF runs, including blank lines. Preserve them on
    # output; they are not empty comment slots. Bare newlines are out of scope.
    if not data or len(data) > 1024*1024 or b"\0" in data or not data.endswith(b"\r\n"):
        raise ValueError("invalid TH08 music text framing")
    lines = data.split(b"\r\n")
    if any(b"\r" in line or b"\n" in line for line in lines):
        raise ValueError("TH08 music text requires CRLF")
    tracks, paths, current, at = [], set(), None, 0
    for raw in lines:
        if raw.startswith(b"@"):
            if not re.fullmatch(rb"@bgm/[A-Za-z0-9_]+\.mid", raw) or len(raw)-1 > 63:
                raise ValueError("invalid TH08 music playback path")
            path = raw[1:].decode("ascii")
            if path in paths or len(tracks) >= 32:
                raise ValueError("duplicate or excessive TH08 music tracks")
            if current is not None and not current[1]:
                raise ValueError("missing TH08 music title")
            paths.add(path)
            current = (path, [])
            tracks.append(current)
        elif raw:
            if current is None:
                if b"@" in raw:
                    raise ValueError("ambiguous TH08 music preamble marker")
            else:
                fields = current[1]
                # Original comments include 66/68-byte lines. Preserve them,
                # including the observed overlap, but new text must fit 63.
                if len(fields) >= 8 or len(raw) > (63 if not fields else 128):
                    raise ValueError("TH08 music field exceeds bounded record")
                fields.append(MusicField(current[0], "title" if not fields else "comment",
                                         0 if not fields else len(fields)-1, at, raw))
        at += len(raw)+2
    if not tracks or any(not fields for _, fields in tracks):
        raise ValueError("missing TH08 music tracks/title")
    return tuple(MusicTrack(path, tuple(fields)) for path, fields in tracks)


def parsed_records(data):
    """Model byte copies into the 32 zeroed 658-byte records, before rendering."""
    tracks = parse_music(data)
    output = bytearray(32*658)
    for index, track in enumerate(tracks):
        base = index*658
        path = track.path.encode("ascii")
        output[base:base+len(path)] = path
        for field in track.fields:
            start = base+64 if field.field == "title" else base+130+66*field.line
            if field.field == "comment":
                output[start:start+66] = bytes(66)
            output[start:start+len(field.data)] = field.data
    return bytes(output)


def compile_music(original, replacements):
    tracks = parse_music(original)
    fields = {(field.track, field.field, field.line): field for track in tracks for field in track.fields}
    if not isinstance(replacements, (list, tuple)):
        raise ValueError("TH08 music replacements must be a list")
    selected = {}
    for replacement in replacements:
        if not isinstance(replacement, dict) or set(replacement) != {"track", "field", "line", "text"}:
            raise ValueError("unsupported TH08 music replacement fields")
        track, field, line, text = (replacement[key] for key in ("track", "field", "line", "text"))
        if (not isinstance(track, str) or not isinstance(field, str) or type(line) is not int or
                field not in ("title", "comment") or line < 0 or (field == "title" and line != 0)):
            raise ValueError("invalid TH08 music selector")
        key = (track, field, line)
        if key not in fields or key in selected:
            raise ValueError("missing/duplicate TH08 music selector")
        if not isinstance(text, str) or not text or text.startswith("@") or any(c in text for c in "\0\r\n\t"):
            raise ValueError("TH08 music text must be a nonempty single field")
        escaped = text.replace("%", "%%")
        try:
            encoded = escaped.encode("cp936", errors="strict")
        except UnicodeEncodeError as error:
            raise ValueError("TH08 music text is not representable in CP936") from error
        if len(encoded) > 63 or encoded.decode("cp936", errors="strict") != escaped:
            raise ValueError("TH08 music text exceeds the 63-byte copy/format capacity")
        selected[key] = encoded
    output, previous = bytearray(), 0
    for field in sorted(fields.values(), key=lambda item: item.offset):
        output.extend(original[previous:field.offset])
        output.extend(selected.get((field.track, field.field, field.line), field.data))
        previous = field.offset+len(field.data)
    output.extend(original[previous:])
    result = bytes(output)
    after = parse_music(result)
    if [track.path for track in after] != [track.path for track in tracks]:
        raise ValueError("TH08 music playback paths changed")
    for before_track, after_track in zip(tracks, after):
        if len(before_track.fields) != len(after_track.fields):
            raise ValueError("TH08 music field count changed")
        for before, compiled in zip(before_track.fields, after_track.fields):
            expected = selected.get((before.track, before.field, before.line), before.data)
            if compiled.data != expected:
                raise ValueError("TH08 music field changed unexpectedly")
    return result


def profile_source(candidate, replacements):
    selected = {(row["track"], row["field"], row["line"]) for row in replacements}
    tracks = parse_music(candidate)
    fields = [(658*i+(64 if field.field == 'title' else 130+66*field.line),field.offset,len(field.data))
               for i, track in enumerate(tracks) for field in track.fields
               if (field.track, field.field, field.line) in selected]
    offsets = [row[0] for row in fields]
    if not offsets:
        raise ValueError("TH08 music profile requires selected fields")
    guard = next(row for row in load_json(ROOT/"game-adapters/legacy/th08/research/input-lock.json")["resources"]
                 if row["file_name"] == "musiccmt.txt")
    original_digest = sha256_byte_list(guard["sha256"].upper())
    candidate_digest = sha256_byte_list(hashlib.sha256(candidate).hexdigest().upper())
    records_digest = sha256_byte_list(hashlib.sha256(parsed_records(candidate)).hexdigest().upper())
    return ("// Generated music metadata only. No original resource bytes.\n#pragma once\n"
            '#include "music_profile_types.hpp"\nnamespace lilypatch::th08 {\n'
            f"static constexpr patch_core::Sha256Digest kMusicCandidateDigest{{{candidate_digest}}};\n"
            f"static constexpr patch_core::Sha256Digest kMusicOriginalDigest{{{original_digest}}};\n"
            f"static constexpr std::uint32_t kMusicOriginalLength = {guard['byte_length']};\n"
            f"static constexpr patch_core::Sha256Digest kMusicRecordsDigest{{{records_digest}}};\n"
            f"static constexpr std::size_t kMusicCandidateLength = {len(candidate)};\n"
            f"static constexpr std::size_t kMusicRecordCount = {len(tracks)};\n"
            f"static constexpr std::array<std::size_t,{len(offsets)}> kMusicTextOffsets{{{','.join(map(str,offsets))}}};\n"
            f"static constexpr std::array<MusicFieldProfile,{len(fields)}> kMusicFields{{{{"+','.join('{'+','.join(map(str,row))+'}' for row in fields)+"}};\n"
            "static constexpr MusicProfile kMusicProfile{kMusicCandidateLength,kMusicCandidateDigest,kMusicRecordsDigest,kMusicRecordCount,kMusicFields};\n}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("recipe", "original", "output", "report"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    build = (ROOT/"build/th08").resolve()
    paths = [args.original.resolve(), args.output.resolve(), args.report.resolve()]
    if args.profile:
        paths.append(args.profile.resolve())
    if (any(not path.is_relative_to(build) for path in paths) or len(set(paths)) != len(paths) or
            args.recipe.resolve() in paths[1:]):
        raise ValueError("TH08 music inputs/outputs must be distinct files under build/th08")
    recipe = load_json(args.recipe)
    if (recipe.get("schema") != "lilypatch.th08.music-replacements.v1" or
            recipe.get("research_only") is not True or recipe.get("resource") != "musiccmt.txt"):
        raise ValueError("unsupported TH08 music research recipe")
    lock = load_json(ROOT/"game-adapters/legacy/th08/research/input-lock.json")
    guard = next(row for row in lock["resources"] if row["file_name"] == "musiccmt.txt")
    original = read_locked_asset(args.original, guard)
    candidate = compile_music(original, recipe["replacements"])
    profile = profile_source(candidate, recipe["replacements"]) if args.profile else None
    report = dict(research_only=True, runtime_support=False, resource=recipe["resource"],
                  original_sha256=guard["sha256"], candidate_sha256=hashlib.sha256(candidate).hexdigest().upper(),
                  candidate_byte_length=len(candidate), track_count=len(parse_music(candidate)),
                  replacement_count=len(recipe["replacements"]), playback_paths_unchanged=True)
    report_text = json.dumps(report, indent=2) + '\n'
    report_bytes = report_text.replace('\n', os.linesep).encode('utf-8')
    outputs = [(args.output, candidate), (args.report, report_bytes)]
    if args.profile and (not args.profile.exists() or args.profile.read_text(encoding='utf-8') != profile):
        outputs.append((args.profile, profile.replace('\n', os.linesep).encode('utf-8')))
    write_staged_outputs(outputs)
    print(f"TH08 music text compiled: {len(recipe['replacements'])} fields; no DB generated.")


if __name__ == "__main__":
    main()
