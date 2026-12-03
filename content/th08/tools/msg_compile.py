"""TH08-only UTF-8 text replacement compiler; untouched MSG bytes stay intact.

This does not create a DB or authorize a runtime candidate. Callers must pin the
original identity and separately generate a complete candidate/source profile.
The CLI enforces the TH08 research lock and writes only under build/th08.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "content/tools"))
from content_source import load_json
from atomic_file import write_staged_outputs
from locked_file import read_locked_asset
from msg_records import iter_msg_records, read_dense_msg_entries

TEXT_OPCODES = (3, 8, 16, 19, 20)
DRAWING_OPCODES = (3, 16, 19, 20)


@dataclass(frozen=True)
class Record:
    offset: int
    time: int
    opcode: int
    payload: bytes


@dataclass(frozen=True)
class CompiledText:
    instruction: int
    encrypted_offset: int
    opcode: int
    text: str
    encoded: bytes


@dataclass(frozen=True)
class CompiledMessage:
    data: bytes
    texts: tuple
    instruction_count: int


def text_bytes(record):
    skip = 4 if record.opcode in (3, 8) else 0
    if record.opcode not in TEXT_OPCODES or len(record.payload) <= skip:
        raise ValueError("missing TH08 encrypted text")
    decoded = bytes(value ^ 0x77 for value in record.payload[skip:])
    end = decoded.find(b"\0")
    if end < 0 or any(decoded[end:]) or end >= 64:
        raise ValueError("invalid TH08 text terminator, padding or capacity")
    return decoded[:end]


def parse_message(data):
    header, entries = read_dense_msg_entries(data)
    rows = []
    for at, time, opcode, length in iter_msg_records(data, header):
        record = Record(at, time, opcode, data[at+4:at+4+length])
        if opcode in TEXT_OPCODES:
            text_bytes(record)
        rows.append(record)
    boundaries = {row.offset for row in rows}
    if any(entry not in boundaries for entry in entries):
        raise ValueError("TH08 MSG entry inside instruction")
    return entries, tuple(rows)


def encode_text(text):
    if not isinstance(text, str) or not text or any(c in text for c in "\0\r\n\t"):
        raise ValueError("TH08 dialogue replacement must be a nonempty single line")
    # A source '%' is literal text. The original formatter receives no args.
    escaped = text.replace("%", "%%")
    try:
        raw = escaped.encode("cp936", errors="strict")
    except UnicodeEncodeError as error:
        raise ValueError("TH08 dialogue is not representable in CP936") from error
    if raw.decode("cp936", errors="strict") != escaped or len(raw) >= 64:
        raise ValueError("TH08 formatted text exceeds the 63-byte buffer capacity")
    return raw


def compile_message(original, replacements):
    entries, rows = parse_message(original)
    if not isinstance(replacements, (list, tuple)):
        raise ValueError("TH08 replacements must be a list")
    selected = {}
    for replacement in replacements:
        if not isinstance(replacement, dict) or set(replacement) != {"entry", "time", "opcode", "occurrence", "text"}:
            raise ValueError("unsupported TH08 replacement fields")
        entry, time, opcode, occurrence = (replacement[key] for key in ("entry", "time", "opcode", "occurrence"))
        if any(type(value) is not int for value in (entry, time, opcode, occurrence)) or not (
                0 <= entry < len(entries) and 0 <= time <= 65535 and occurrence >= 0 and opcode in DRAWING_OPCODES):
            raise ValueError("invalid TH08 dialogue selector")
        begin = entries[entry]
        end = min((value for value in entries if value > begin), default=len(original))
        matches = [i for i, row in enumerate(rows) if begin <= row.offset < end and (row.time, row.opcode) == (time, opcode)]
        if occurrence >= len(matches):
            raise ValueError("TH08 dialogue selector did not match")
        index = matches[occurrence]
        if index in selected:
            raise ValueError("duplicate TH08 physical text instruction (including aliased entries)")
        selected[index] = (replacement["text"], encode_text(replacement["text"]))
    body, rebased, texts = bytearray(), {}, []
    header = 4+4*len(entries)
    for index, row in enumerate(rows):
        at = header+len(body)
        rebased[row.offset] = at
        payload = row.payload
        if index in selected:
            text, raw = selected[index]
            padded = raw + bytes(4-len(raw)%4)
            skip = 4 if row.opcode == 3 else 0
            payload = payload[:skip] + bytes(value ^ 0x77 for value in padded)
            texts.append(CompiledText(index, at+4+skip, row.opcode, text, raw))
        body.extend(struct.pack("<HBB", row.time, row.opcode, len(payload)))
        body.extend(payload)
    updated = tuple(rebased[value] for value in entries)
    candidate = struct.pack("<I", len(entries)) + struct.pack(f"<{len(entries)}I", *updated) + body
    # Read our output through the same strict framing checks before publishing.
    after_entries, after_rows = parse_message(candidate)
    if after_entries != updated or len(after_rows) != len(rows):
        raise ValueError("TH08 MSG framing changed")
    for index, (before, after) in enumerate(zip(rows, after_rows)):
        if (before.time, before.opcode) != (after.time, after.opcode) or (index not in selected and before.payload != after.payload):
            raise ValueError("unselected TH08 instruction changed")
        if index in selected and (text_bytes(after) != selected[index][1] or
                (before.opcode == 3 and before.payload[:4] != after.payload[:4])):
            raise ValueError("TH08 text bytes or instruction arguments changed")
    return CompiledMessage(bytes(candidate), tuple(texts), len(rows))


def verify_roundtrip(thmsg, candidate, directory):
    directory = Path(directory)
    compiled, dump, rebuilt = (directory/name for name in ("candidate.dat", "candidate.txt", "rebuilt.dat"))
    compiled.write_bytes(candidate)
    subprocess.run([str(thmsg), "-d8", str(compiled), str(dump)], check=True, timeout=15)
    subprocess.run([str(thmsg), "-c8", str(dump), str(rebuilt)], check=True, timeout=15)
    if rebuilt.read_bytes() != candidate:
        raise ValueError("TH08 compiled MSG thmsg roundtrip mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("recipe", "original", "output", "report", "thmsg"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    build = (ROOT/"build/th08").resolve()
    paths = [args.original.resolve(), args.output.resolve(), args.report.resolve()]
    if (any(not path.is_relative_to(build) for path in paths) or len(set(paths)) != 3 or
            args.recipe.resolve() in paths[1:]):
        raise ValueError("TH08 original/output/report must be distinct files under build/th08")
    recipe = load_json(args.recipe)
    if recipe.get("schema") != "lilypatch.th08.msg-replacements.v1" or recipe.get("research_only") is not True:
        raise ValueError("unsupported TH08 research recipe")
    lock = load_json(ROOT/"game-adapters/legacy/th08/research/input-lock.json")
    guard = next((row for row in lock["resources"] if row["file_name"] == recipe.get("resource") and
                  row["file_name"].startswith("msg") and row["file_name"].endswith(".dat")), None)
    if not guard:
        raise ValueError("TH08 MSG resource is not locked")
    original = read_locked_asset(args.original, guard)
    result = compile_message(original, recipe["replacements"])
    report = dict(research_only=True, resource=recipe["resource"], original_sha256=guard["sha256"],
        candidate_sha256=hashlib.sha256(result.data).hexdigest().upper(), candidate_byte_length=len(result.data),
        instruction_count=result.instruction_count, replacement_count=len(result.texts),
        length_delta=len(result.data)-len(original), thmsg_roundtrip_exact=True,
        selected=[dict(instruction=t.instruction, encrypted_offset=t.encrypted_offset, opcode=t.opcode,
                       text=t.text, encoded_bytes=len(t.encoded)) for t in result.texts])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="msg-compile-", dir=args.output.parent) as temporary:
        verify_roundtrip(args.thmsg, result.data, temporary)
    report_text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    report_bytes = report_text.replace('\n', os.linesep).encode('utf-8')
    write_staged_outputs(((args.output, result.data), (args.report, report_bytes)))
    print(f"TH08 MSG compiled: {len(result.texts)} replacements; {len(result.data)-len(original):+d} bytes.")


if __name__ == "__main__":
    main()
