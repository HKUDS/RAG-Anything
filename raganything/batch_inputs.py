"""Input directory discovery shared by the batch processing entry points."""

import os
import stat
from collections.abc import Iterator
from pathlib import Path


def _matches_file(path: Path, expected: os.stat_result) -> bool:
    try:
        return os.path.samestat(path.stat(), expected)
    except OSError:
        return False


def iter_batch_candidates(
    folder: Path, recursive: bool, output_dir: Path | None
) -> Iterator[Path]:
    """Walk an input folder without descending into a nested output directory."""
    if not recursive:
        yield from folder.glob("*")
        return

    if output_dir is None:
        yield from folder.rglob("*")
        return

    output = output_dir.resolve()
    try:
        source_stat = folder.stat()
        output_stat = output.stat()
    except OSError:
        # No existing output directory to prune.
        yield from folder.rglob("*")
        return

    # Compare filesystem identities because resolve() may retain the caller's
    # spelling on a case-insensitive filesystem. Checking the parents also
    # keeps scanning the source when it is itself the output directory.
    if not stat.S_ISDIR(output_stat.st_mode) or not any(
        _matches_file(parent, source_stat) for parent in output.parents
    ):
        yield from folder.rglob("*")
        return

    for directory, subdirs, filenames in os.walk(folder):
        current = Path(directory)
        subdirs[:] = [
            name for name in subdirs if not _matches_file(current / name, output_stat)
        ]
        yield from (current / name for name in filenames)
