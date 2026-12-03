"""Read and verify the bytes selected by a content or import lock."""

from hashlib import sha256
from pathlib import Path
from stat import S_ISREG


def relative_source_files(source: Path) -> list[str]:
    """List file names relative to the source root, keeping their original case."""
    return [path.relative_to(source).as_posix() for path in source.rglob('*') if path.is_file()]


def read_sized_file(path: Path, length: int) -> bytes:
    path = Path(path)
    info = path.stat(follow_symlinks=False)
    if not S_ISREG(info.st_mode) or type(length) is not int or info.st_size != length:
        raise ValueError(f"length or link refused: {path.name}")
    with path.open('rb') as stream:
        data = stream.read(length + 1)
    if len(data) != length:
        raise ValueError(f"length or link refused: {path.name}")
    return data


def read_locked_file(path: Path, length: int, digest: str, *, uppercase: bool = False) -> bytes:
    data = read_sized_file(path, length)
    actual = sha256(data).hexdigest()
    if (actual.upper() if uppercase else actual) != digest:
        raise ValueError(f"SHA-256 refused: {Path(path).name}")
    return data


def read_locked_asset(path: Path, identity: dict) -> bytes:
    """Read the uppercase SHA-256 convention used by owned assets and research locks."""
    return read_locked_file(path, identity['byte_length'], identity['sha256'], uppercase=True)
