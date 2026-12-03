"""Extract explicitly named game resources from a verified DAT copy."""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


@contextmanager
def extract_verified_dat(root, game, dat, expected_sha256, names):
    names = tuple(names)
    if (not names or any(not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', name) for name in names)
            or len({name.lower() for name in names}) != len(names)):
        raise ValueError('DAT extraction requires distinct resource file names')
    work = root / 'build' / game / 'verified-dat'
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='extract-', dir=work) as temporary:
        stage = Path(temporary)
        snapshot = stage / (game + '.dat')
        shutil.copyfile(dat, snapshot)
        digest = sha256()
        with snapshot.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        actual = digest.hexdigest()
        if actual != expected_sha256.lower():
            raise ValueError('original DAT identity differs')
        guard = dict(sha256=actual, byte_length=snapshot.stat().st_size)
        extracted = stage / 'original'
        extracted.mkdir()
        thdat = root.parent / 'tools/thtk/bin/thdat.exe'
        subprocess.run([str(thdat), '-x' + game[2:], '-C', str(extracted), str(snapshot), *names],
                       check=True, stdout=subprocess.DEVNULL)
        yield guard, extracted
