"""Readable UTF-8 delivery objects; native scripts are offline reference fixtures.

The runtime derives slots from the hash-locked original. JSON cannot supply
opcodes, addresses, command parameters or arbitrary byte replacements.
"""
import json
from pathlib import Path
from text_compile import INPUT_LOCK
from msg_compile import encode_text
from end_compile import check_text_bytes
from json_objects import TEXT_V1_SCHEMA as SCHEMA, is_unicode_literal, text_v1_entries
from json_objects import parse_utf8_json as load
from locked_file import read_locked_file

ROOT = Path(__file__).resolve().parents[3]
COMPLETE = ROOT / 'content/th08/source/text-json'


def validate(data, resource):
    if not data or len(data) > 1024 * 1024:
        raise ValueError('text document size outside runtime limit')
    doc = load(data)
    entries = text_v1_entries(doc, 'th08_100d', resource)
    if entries is None or not 0 < len(entries) <= 4096:
        raise ValueError('invalid text document identity/layout')
    ending = resource.endswith('.end')
    for key, entry in entries.items():
        if (not key or set(entry) != {'original_lines', 'translated_lines'} or
                any(not isinstance(entry[k], list) or not 0 < len(entry[k]) <= 256
                    for k in ('original_lines', 'translated_lines'))):
            raise ValueError('invalid text slot')
        for text in entry['original_lines']:
            if not isinstance(text, str) or not text or any(ord(c) < 32 or ord(c) == 127 for c in text):
                raise ValueError('invalid original text')
        for text in entry['translated_lines']:
            if not is_unicode_literal(text, 4096):
                raise ValueError('invalid Unicode translation literal')
        if len(entry['translated_lines']) > (4 if ending else 2):
            raise ValueError('translation exceeds verified paragraph/box line count')
    if data != (json.dumps(doc, ensure_ascii=False, indent=2)+'\n').encode('utf-8'):
        raise ValueError('text source requires literal UTF-8, two-space indentation and LF')
    return doc


def minimum_launcher_version(doc):
    """Only content that the old compiler could not express raises the floor."""
    ending = doc['resource'].endswith('.end')
    try:
        for entry in doc['entries'].values():
            for text in entry['translated_lines']:
                if not ending:
                    encode_text(text)
                    continue
                escaped = text.replace('%', '%%')
                raw = escaped.encode('cp936')
                if raw.decode('cp936') != escaped:
                    return '0.1.6'
                check_text_bytes(raw + (b' ' if len(raw) % 2 else b''))
    except ValueError:
        return '0.1.6'
    return '0.1.3'


def build_json_texts(source=COMPLETE, *, upstream_lock=None, resources=None):
    manifest = source / 'source-manifest.json'
    return validate_text_source(source, manifest.read_bytes(), upstream_lock=upstream_lock, resources=resources)


def validate_text_source(source, manifest_bytes, *, upstream_lock=None, resources=None):
    if upstream_lock is None:
        from translation_source import verify_source
        upstream_lock = verify_source()
    imported = {r['path']: r for r in upstream_lock['files'] if r['path'].endswith('.jdiff')}
    lock = load(manifest_bytes)
    if (lock.get('schema') != 'lilypatch.th08.text-source.v1' or
            lock.get('target_id') != 'th08_100d'):
        raise ValueError('invalid text source lock')
    if resources is None:
        resources = load(INPUT_LOCK.read_bytes())['resources']
    originals = {r['file_name']: r for r in resources}
    expected = {'source-manifest.json'}
    result = []
    for entry in lock['resources']:
        name = entry['file']
        original = originals.get(name)
        filename = name + '.json'
        if (not original or not name.endswith(('.dat', '.end')) or
                entry['source'] != name+'.jdiff' or entry['source'] not in imported or
                entry['source_sha256'] != imported[entry['source']]['sha256'] or
                entry['path'] != 'data/' + name or entry['asset'] != 'data/' + filename or
                entry['original_length'] != original['byte_length'] or
                entry['original_sha256'] != original['sha256'] or filename in expected):
            raise ValueError('invalid text source mapping/guard')
        data = read_locked_file(source / filename, entry['json_length'], entry['json_sha256'], uppercase=True)
        validate(data, entry['path'])
        expected.add(filename)
        result.append((entry, data))
    if (len(result) != 44 or {e['source'] for e, _ in result} != set(imported) or
            {p.name for p in source.iterdir()} != expected):
        raise ValueError('text JSON source set mismatch')
    return result


def reference_text(original, doc):
    """Offline oracle only; no native script is placed in the production DB."""
    from text_compile import compile_dialogue, compile_ending
    if doc['resource'].endswith('.end'):
        translated = {k: {'lines': e['translated_lines']} for k, e in doc['entries'].items()}
        return compile_ending(original, translated)
    translated = {}
    for key, entry in doc['entries'].items():
        group, slot = key.split('/', 1)
        translated.setdefault(group, {})[slot] = {'lines': entry['translated_lines']}
    return compile_dialogue(original, translated)


def locked_reference_text(original, doc):
    """Keep old reference hashes for old content, check structure for new content."""
    if minimum_launcher_version(doc)=='0.1.6':
        doc = {**doc, 'entries': {key: {**entry, 'translated_lines': ['A']*len(entry['translated_lines'])}
                                 for key,entry in doc['entries'].items()}}
    return reference_text(original,doc)
