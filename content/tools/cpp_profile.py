"""Format constants for generated C++ profiles."""
import re


def sha256_byte_list(digest: str) -> str:
    """Render the bytes without braces, preserving the input hex case."""
    if not re.fullmatch(r'[0-9A-Fa-f]{64}', digest):
        raise ValueError("expected a 64-digit SHA-256 hex string")
    return ','.join('0x' + digest[i:i + 2] for i in range(0, len(digest), 2))


def locked_sha256_byte_list(digest: str) -> str:
    """Format an evidence lock digest, which requires uppercase hex."""
    if not re.fullmatch(r'[0-9A-F]{64}', digest):
        raise ValueError("invalid locked digest")
    return sha256_byte_list(digest)


def sha256_initializer(digest: str) -> str:
    return '{' + sha256_byte_list(digest) + '}'


def direct_image_locks(rows) -> str:
    entries = []
    for row in rows:
        digest = sha256_initializer(row['original_sha256'])
        entries.append(f'{{"{row["resource_path"]}",{digest},{row["original_bytes"]},'
                       f'{row["width"]},{row["height"]}}},\n')
    return (f'inline constexpr std::array<new_engine::DirectImageLock,{len(rows)}> kDirectImages = {{{{\n'
            + ''.join(entries) + '}};\n')
