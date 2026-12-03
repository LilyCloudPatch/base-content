"""Stage and verify output bytes before publishing files."""

from collections.abc import Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import tempfile

from locked_file import read_sized_file


def write_atomic(path: Path, data: bytes, *, only_if_changed: bool = False) -> None:
    if only_if_changed:
        try:
            if path.read_bytes() == data:
                return
        except FileNotFoundError:
            pass
    with _stage_file(path, data) as pending:
        os.replace(pending, path)


@contextmanager
def exclusive_output(path: Path) -> Iterator[None]:
    """Take a nonblocking process lock for a set of generated outputs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the lock file at a stable name. Closing its handle releases the
    # lock even if the build process exits unexpectedly.
    with path.open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def write_staged_outputs(outputs: Iterable[tuple[Path, bytes]], *, only_if_changed: bool = False) -> None:
    """Stage every file and restore prior destinations if a later replace fails."""
    with ExitStack() as staged:
        pending_files = []
        backups = {}
        replaced = []
        retained = set()
        try:
            for path, data in outputs:
                try:
                    previous = path.read_bytes()
                except FileNotFoundError:
                    backups[path] = None
                else:
                    if only_if_changed and previous == data:
                        continue
                    backups[path] = _write_verified_temp(path, previous, path.parent)
                pending_files.append((staged.enter_context(_stage_file(path, data)), path))

            for pending, path in pending_files:
                os.replace(pending, path)
                replaced.append(path)
        except OSError as error:
            failures = []
            for path in reversed(replaced):
                backup = backups[path]
                try:
                    if backup is None:
                        path.unlink()
                    else:
                        os.replace(backup, path)
                except OSError as restore_error:
                    if backup is not None:
                        retained.add(backup)
                        failures.append(f'{path}: {restore_error} (backup: {backup})')
                    else:
                        failures.append(f'{path}: {restore_error}')
            if failures:
                raise OSError('Could not restore prior outputs: ' + '; '.join(failures)) from error
            raise
        finally:
            for backup in backups.values():
                if backup is not None and backup not in retained:
                    backup.unlink(missing_ok=True)


def publish_staged_import(source: Path, output: Path, sidecars=()) -> None:
    """Move a validated first import and its staged outputs into unused paths."""
    moves = ((source, output), *sidecars)
    destinations = {destination for _, destination in moves}
    if len(destinations) != len(moves):
        raise ValueError('duplicate import destination')
    for destination in destinations:
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f'import destination exists: {destination}')
        destination.parent.mkdir(parents=True, exist_ok=True)

    with ExitStack() as rollback:
        for staged, destination in moves:
            if destination.exists() or destination.is_symlink():
                raise FileExistsError(f'import destination exists: {destination}')
            staged.rename(destination)
            rollback.callback(destination.rename, staged)
        rollback.pop_all()


def publish_owned_sources(root: Path, outputs: Mapping[str, bytes], *, work: Path) -> None:
    """Publish verified missing files in order, leaving existing sources untouched."""
    root = root.resolve()
    missing = {}
    destinations = set()
    for relative, data in outputs.items():
        path = Path(relative)
        destination = root / path
        if (path.anchor or not path.parts or '..' in path.parts or destination in destinations
                or destination.parent.resolve() != destination.parent):
            raise ValueError(f'invalid owned source path: {relative}')
        destinations.add(destination)
        if not _matches_owned_source(destination, data):
            missing[destination] = data

    with ExitStack() as staged:
        pending = {path: staged.enter_context(_stage_file(path, data, directory=work))
                   for path, data in missing.items()}
        for path in pending:
            path.parent.mkdir(parents=True, exist_ok=True)
        for path, temporary in pending.items():
            try:
                _publish_new_file(temporary, path)
            except FileExistsError:
                # Another import may have published after preflight.
                if not _matches_owned_source(path, missing[path]):
                    raise


def _matches_owned_source(path: Path, data: bytes) -> bool:
    try:
        if read_sized_file(path, len(data)) == data:
            return True
    except FileNotFoundError:
        return False
    except ValueError as error:
        raise ValueError(f'owned source differs or is not a regular file: {path}') from error
    raise ValueError(f'owned source differs: {path}')


def _publish_new_file(staged: Path, path: Path) -> None:
    # Windows rename refuses to replace a destination. POSIX rename replaces
    # it, so publish a hard link instead and let the staging cleanup unlink it.
    if os.name == 'nt':
        os.rename(staged, path)
    else:
        os.link(staged, path)


@contextmanager
def _stage_file(path: Path, data: bytes, *, directory: Path | None = None) -> Iterator[Path]:
    directory = path.parent if directory is None else directory
    directory.mkdir(parents=True, exist_ok=True)
    pending = _write_verified_temp(path, data, directory)
    try:
        yield pending
    finally:
        pending.unlink(missing_ok=True)


def _write_verified_temp(path: Path, data: bytes, directory: Path) -> Path:
    fd, name = tempfile.mkstemp(prefix='.lilypatch-', dir=directory)
    pending = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        if pending.read_bytes() != data:
            raise ValueError(f'output readback mismatch: {path}')
        return pending
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
