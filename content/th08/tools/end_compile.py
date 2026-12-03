"""Compile selected TH08 END text rows; preserve NUL arguments and commands.

This terminal does not produce a DB or authorize runtime sources. The exact
1.00d original must match the research lock; all generated files stay in build.
"""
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

NUMERIC_ARGUMENTS = {**dict.fromkeys("0123Mvcv", 1), **dict.fromkeys("Vswr", 2), "a": 3}
PATH_COMMANDS = {"b": "data/", "m": "bgm/", "F": "data/"}


@dataclass(frozen=True)
class EndRow:
    line: int
    offset: int
    data: bytes  # Includes the exact NUL terminator, but excludes LF.
    command: str = ""

    @property
    def text(self):
        return not self.command


def check_text_bytes(data):
    # The original dispatcher examines only the first byte of each pair.
    # Its zeroed format area is 68 bytes; retain the observed 64-byte maximum.
    if (not data or len(data) > 64 or len(data) % 2 or
            any(value in (0, 10, 13) for value in data) or
            any(value == 64 for value in data[::2])):
        raise ValueError("TH08 END text must fit 64 bytes in safe two-byte steps")


def parse_end(data):
    if not data or len(data) > 1024 * 1024 or not data.endswith(b"@z\n\0\n") or b"\r" in data:
        raise ValueError("TH08 END requires LF records and the locked terminal form")
    rows, offset, terminal = [], 0, False
    for line, raw in enumerate(data.split(b"\n")[:-1]):
        if terminal:
            if raw != b"\0" or offset + 2 != len(data):
                raise ValueError("unexpected END records after @z")
        elif raw == b"@z":
            terminal = True
            rows.append(EndRow(line, offset, raw, "z"))
        elif raw.startswith(b"@"):
            if len(raw) < 3 or raw[-1:] != b"\0":
                raise ValueError("unterminated TH08 END command")
            command = chr(raw[1])
            arguments = raw[2:-1].split(b"\0")
            if command in NUMERIC_ARGUMENTS:
                if (len(arguments) != NUMERIC_ARGUMENTS[command] or
                        any(not re.fullmatch(rb"[0-9]+", arg) or int(arg) > 2147483647 for arg in arguments)):
                    raise ValueError("invalid TH08 END numeric arguments")
                if command == "V" and int(arguments[1]) == 0:
                    raise ValueError("zero END scroll divisor")
                if command == "a" and int(arguments[0]) >= 16:
                    raise ValueError("END animation slot outside original array")
            elif command in PATH_COMMANDS:
                if (len(arguments) != 1 or not re.fullmatch(rb"[a-zA-Z0-9_/.-]+", arguments[0]) or
                        not arguments[0].startswith(PATH_COMMANDS[command].encode()) or
                        any(part in (b"", b".", b"..") for part in arguments[0].split(b"/"))):
                    raise ValueError("invalid TH08 END resource path")
            elif command != "R" or arguments != [b""]:
                raise ValueError("unknown TH08 END command")
            rows.append(EndRow(line, offset, raw, command))
        else:
            if raw[-1:] != b"\0":
                raise ValueError("unterminated TH08 END text")
            check_text_bytes(raw[:-1])
            rows.append(EndRow(line, offset, raw))
        offset += len(raw) + 1
    return tuple(rows)


def compile_end(original, replacements):
    rows = parse_end(original)
    fields = {row.line: row for row in rows if row.text}
    if not isinstance(replacements, (list, tuple)):
        raise ValueError("TH08 END replacements must be a list")
    selected = {}
    for replacement in replacements:
        if not isinstance(replacement, dict) or set(replacement) != {"line", "text"}:
            raise ValueError("unsupported TH08 END replacement fields")
        line, text = replacement["line"], replacement["text"]
        if type(line) is not int or line not in fields or line in selected:
            raise ValueError("missing, command or duplicate TH08 END text line")
        if not isinstance(text, str) or not text or any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise ValueError("TH08 END text must be a nonempty single line")
        escaped = text.replace("%", "%%")
        try:
            encoded = escaped.encode("cp936", errors="strict")
        except UnicodeEncodeError as error:
            raise ValueError("TH08 END text is not representable in CP936") from error
        if encoded.decode("cp936", errors="strict") != escaped:
            raise ValueError("TH08 END CP936 roundtrip mismatch")
        check_text_bytes(encoded)
        selected[line] = encoded + b"\0"
    parts, previous = [], 0
    for row in rows:
        if row.line in selected:
            parts.extend((original[previous:row.offset], selected[row.line]))
            previous = row.offset + len(row.data)
    parts.append(original[previous:])
    candidate = b"".join(parts)
    after = parse_end(candidate)
    if len(after) != len(rows) or any(
            (a.line, a.command, a.data) != (b.line, b.command, selected.get(b.line, b.data))
            for a, b in zip(after, rows)):
        raise ValueError("TH08 END untouched records changed")
    return candidate


def profile_source(candidate, replacements, resource="end00b.end"):
    selected = {replacement["line"] for replacement in replacements}
    offsets = [row.offset for row in parse_end(candidate) if row.line in selected and row.text]
    if not offsets or len(offsets) != len(replacements):
        raise ValueError("END profile requires unique selected text fields")
    digest = sha256_byte_list(hashlib.sha256(candidate).hexdigest().upper())
    guard = next((row for row in load_json(ROOT / "game-adapters/legacy/th08/research/input-lock.json")["resources"]
                  if row["file_name"] == resource and resource.endswith(".end")), None)
    if not guard:
        raise ValueError("END profile requires a locked original resource")
    original_digest = sha256_byte_list(guard["sha256"].upper())
    return ("// Generated END research metadata only; no original resource bytes.\n#pragma once\n"
            '#include "patch_core/runtime_resources.hpp"\n#include <array>\nnamespace lilypatch::th08 {\n'
            f"inline constexpr patch_core::Sha256Digest kEndCandidateDigest{{{digest}}};\n"
            f"inline constexpr patch_core::Sha256Digest kEndOriginalDigest{{{original_digest}}};\n"
            f"inline constexpr std::uint32_t kEndOriginalLength = {guard['byte_length']};\n"
            f'inline constexpr char kEndResourcePath[] = "data/{resource}";\n'
            f"inline constexpr std::size_t kEndCandidateLength = {len(candidate)};\n"
            f"inline constexpr std::array<std::size_t,{len(offsets)}> kEndTextOffsets{{{','.join(map(str,offsets))}}};\n}}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("recipe", "original", "output", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    build = (ROOT / "build/th08").resolve()
    paths = [args.original.resolve(), args.output.resolve(), args.report.resolve()]
    if args.profile:
        paths.append(args.profile.resolve())
    if (any(not path.is_relative_to(build) for path in paths) or len(set(paths)) != len(paths) or
            args.recipe.resolve() in paths[1:]):
        raise ValueError("END input/outputs must be distinct build/th08 files, separate from recipe")
    recipe = load_json(args.recipe)
    if (set(recipe) != {"schema", "research_only", "resource", "replacements"} or
            recipe["schema"] != "lilypatch.th08.end-replacements.v1" or recipe["research_only"] is not True):
        raise ValueError("unsupported TH08 END recipe")
    lock = load_json(ROOT / "game-adapters/legacy/th08/research/input-lock.json")
    guard = next((row for row in lock["resources"]
                  if row["file_name"] == recipe["resource"] and row["file_name"].endswith(".end")), None)
    if not guard:
        raise ValueError("TH08 END resource is not locked")
    original = read_locked_asset(args.original, guard)
    # Decode each original field independently; the binary file contains NULs.
    for row in parse_end(original):
        if row.text and row.data[:-1].decode("cp932").encode("cp932") != row.data[:-1]:
            raise ValueError("TH08 END original CP932 roundtrip mismatch")
    candidate = compile_end(original, recipe["replacements"])
    profile = profile_source(candidate, recipe["replacements"], recipe["resource"]) if args.profile else None
    report = dict(research_only=True, runtime_support=False, resource=recipe["resource"],
                  original_sha256=guard["sha256"], candidate_sha256=hashlib.sha256(candidate).hexdigest().upper(),
                  candidate_byte_length=len(candidate), replacement_count=len(recipe["replacements"]),
                  text_count=sum(row.text for row in parse_end(candidate)), commands_unchanged=True,
                  selected=[dict(line=row.line, offset=row.offset, byte_length=len(row.data)-1)
                            for row in parse_end(candidate) if row.line in {r["line"] for r in recipe["replacements"]}])
    report_text = json.dumps(report, indent=2) + '\n'
    report_bytes = report_text.replace('\n', os.linesep).encode('utf-8')
    outputs = [(args.output, candidate), (args.report, report_bytes)]
    if args.profile and (not args.profile.exists() or args.profile.read_text(encoding='utf-8') != profile):
        outputs.append((args.profile, profile.replace('\n', os.linesep).encode('utf-8')))
    write_staged_outputs(outputs)
    print(f"TH08 END compiled: {len(recipe['replacements'])} text rows; no DB or runtime change.")


if __name__ == "__main__":
    main()
