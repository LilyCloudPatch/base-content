"""UTF-8 JSON helpers for content documents."""

import json

TEXT_V1_SCHEMA = 'lilypatch.text.v1'


def text_v1_entries(document, target_id, resource):
    """Return the entries of a matching parsed text document, or None."""
    if (not isinstance(document, dict) or set(document) != {'schema', 'target_id', 'resource', 'entries'} or
            document['schema'] != TEXT_V1_SCHEMA or document['target_id'] != target_id or
            document['resource'] != resource or not isinstance(document['entries'], dict)):
        return None
    return document['entries']


def is_unicode_literal(text, maximum_utf8_bytes, *, allow_empty=False):
    return (isinstance(text, str) and (allow_empty or bool(text)) and
            len(text.encode('utf-8')) <= maximum_utf8_bytes and
            all(ord(character) >= 32 and ord(character) != 127 for character in text))


def parse_utf8_json(data):
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique_json_object)


def load_fixed_text_json(data, *, size_error):
    if not data or len(data) > 1024 * 1024 or data.startswith(b'\xef\xbb\xbf'):
        raise ValueError(size_error)
    return json.loads(data.decode('utf-8'), object_pairs_hook=lambda pairs: unique_json_object(
        pairs, duplicate_key_error='duplicate JSON key'))


def fixed_text_line_pair(row):
    keys = ('original_lines', 'translated_lines')
    if not isinstance(row, dict) or set(row) != set(keys):
        return None
    lines = []
    for key in keys:
        field = row[key]
        if (not isinstance(field, list) or len(field) != 1 or not isinstance(field[0], str)
                or not field[0] or '\0' in field[0]):
            return None
        lines.append(field[0])
    return tuple(lines)


def encode_utf8_json(document):
    return (json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')


def unique_json_object(pairs, *, duplicate_key_error="duplicate JSON key: {key}"):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(duplicate_key_error.format(key=key))
        result[key] = value
    return result
