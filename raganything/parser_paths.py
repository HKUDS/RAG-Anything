"""Output paths shared by individual parsers and batch processing."""

import hashlib
import os
import sys
from pathlib import Path


def parser_output_dir(base_dir: Path, source: Path) -> Path:
    """Keep the full path fingerprint even when the stem must be shortened."""
    resolved = source.resolve()
    digest = hashlib.md5(str(resolved).encode()).hexdigest()[:8]
    suffix = f"_{digest}"
    # Reserve space for the suffix within a 255-unit filename component.
    # Keep existing long Unicode names on macOS and Windows. Linux counts bytes.
    limit = 255 - len(suffix)
    stem = resolved.stem
    if os.name == "nt" or sys.platform == "darwin":
        stem = stem.encode("utf-16-le")[: 2 * limit].decode("utf-16-le", "ignore")
    else:
        stem = stem.encode("utf-8")[:limit].decode("utf-8", "ignore")
    return base_dir / f"{stem}{suffix}"
