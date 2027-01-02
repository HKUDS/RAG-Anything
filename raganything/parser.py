# type: ignore
"""
Generic Document Parser Utility

This module provides functionality for parsing documents using the built-in
MinerU, Docling, and PaddleOCR parsers, and exposes a small registry for
**in-process** custom parsers (see :func:`register_parser`).

Important notes:

- The custom parser registry is primarily intended for Python usage, where your
  application imports a parser implementation and calls :func:`register_parser`
  before invoking RAGAnything APIs.
- The standalone CLI (``python -m raganything.parser`` or the installed console
  script) does **not** perform automatic plugin discovery; it will only see
  custom parsers that have already been registered in the current process
  (for example via a wrapper script or :mod:`sitecustomize`).

MinerU 2.0 no longer includes LibreOffice document conversion module.
For Office documents (.doc, .docx, .ppt, .pptx), please convert them to PDF
format first.
"""

from __future__ import annotations


import os
import platform
import hashlib
import importlib.metadata
import json
import argparse
import base64
import codecs
import subprocess
import tempfile
import threading
import logging
import re
import time
import urllib.parse
import urllib.request
import shutil
import signal
import sys
import sysconfig
from bisect import bisect_left
from collections import deque
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Dict,
    List,
    Optional,
    Union,
    Tuple,
    Any,
    Iterable,
    Iterator,
)

if TYPE_CHECKING:
    from PIL import Image

from raganything.asset_urls import attach_public_media_urls
from raganything.image_signature import SIGNATURE_BYTES, looks_like_image
from raganything.parser_paths import parser_output_dir
from raganything.mineru_content import (
    MineruContentListV2Error,
    convert_mineru_content_list_v2,
)

_IS_WINDOWS: bool = platform.system() == "Windows"

# The MinerU release line MineruParser drives. MinerU 4.0 replaced the
# ``mineru -p <input> -o <output>`` command line used by _run_mineru_command
# with subcommands (``mineru parse`` ...) that only produce Markdown, so 4.x
# is not supported yet. Keep in sync with pyproject.toml and requirements.txt.
_MINERU_REQUIREMENT = "mineru[core]>=3.4.1,<4"
_MINERU_INSTALL_COMMAND = f'pip install -U "{_MINERU_REQUIREMENT}"'
_MINERU_FIRST_UNSUPPORTED_MAJOR = 4
# How long MinerU may take to stop its own server before it is killed. MinerU
# waits up to 10 seconds for each of its two polite attempts.
_MINERU_STOP_SECONDS = 30
# Every MinerU 3.x release declares Requires-Python "<3.14,>=3.10", so the
# MinerU dependency carries a ``python_version < "3.14"`` marker and newer
# Pythons get RAG-Anything without MinerU (see _mineru_python_note).
_MINERU_LAST_SUPPORTED_PYTHON = (3, 13)


def _mineru_python_unsupported() -> bool:
    """Return True when no supported MinerU release runs on this Python."""
    return sys.version_info[:2] > _MINERU_LAST_SUPPORTED_PYTHON


def _mineru_python_note() -> str:
    """Explain why the MinerU parser is unavailable on this Python."""
    return (
        "MinerU 3.x supports Python 3.10 to 3.13 only, so RAG-Anything does "
        f"not install MinerU on Python {sys.version_info[0]}.{sys.version_info[1]}. "
        "To use the MinerU parser, run RAG-Anything on Python 3.13 or earlier; "
        "on this Python, use the Docling parser instead (pip install docling, "
        'then RAGAnythingConfig(parser="docling")).'
    )


def _mineru_install_advice() -> str:
    """Tell the user how to get a supported MinerU on this Python."""
    if _mineru_python_unsupported():
        return _mineru_python_note()
    return (
        "Install a MinerU 3.x release in this environment: "
        f"{_MINERU_INSTALL_COMMAND}"
    )


# Known MinerU failure signatures mapped to actionable remediation advice.
#
# MinerU runs as a subprocess, so a broken dependency inside its own environment
# surfaces here only as an opaque traceback line. Each entry maps a substring of
# MinerU's stderr to a hint explaining what the user actually has to fix.
_MINERU_KNOWN_FAILURES: Tuple[Tuple[str, str], ...] = (
    (
        "'PageChars' object is not iterable",
        "This is a MinerU/pdftext version incompatibility, not a problem with your document.\n"
        "pdftext 0.7 changed its character-extraction API, and MinerU only handles the new\n"
        "'PageChars' return type from version 3.4.1 onward. Fix it by upgrading MinerU:\n"
        f"    {_MINERU_INSTALL_COMMAND}\n"
        "or, if you must stay on an older MinerU, pin the previous pdftext release:\n"
        '    pip install "pdftext==0.6.3"\n'
        "Office documents (.xls, .xlsx, .doc, .docx, .ppt, .pptx) trigger this most often\n"
        "because they are converted to text-based PDFs, which always take MinerU's pdftext\n"
        "path. As an immediate workaround for those formats, the Docling parser reads them\n"
        'natively without going through MinerU: RAGAnythingConfig(parser="docling").',
    ),
    (
        # rich-click's usage error when MinerU 4.x receives the 3.x command line
        "No such option: -p",
        "The installed MinerU does not accept the `-p` option: MinerU 4.0 replaced the\n"
        "MinerU 3.x command line RAG-Anything drives (`mineru -p <input> -o <output>`)\n"
        "with subcommands that only produce Markdown. MinerU 4.x is not supported yet;\n"
        "install a MinerU 3.x release in this environment:\n"
        f"    {_MINERU_INSTALL_COMMAND}\n"
        "MinerU 3.x supports Python 3.10 to 3.13 only. On Python 3.14 or later, use\n"
        'Python 3.13 or earlier, or the Docling parser: RAGAnythingConfig(parser="docling").',
    ),
)

# How much of MinerU's own output MineruExecutionError quotes: enough for a
# traceback or a CLI usage error without dumping a whole run's progress log.
_MINERU_OUTPUT_TAIL_LINES = 40
_MINERU_OUTPUT_TAIL_CHARS = 4000
# Raw stderr lines buffered while MinerU runs; cleaning drops some of them.
_MINERU_OUTPUT_BUFFER_LINES = 200

# CSI/OSC/two-character escape sequences (colours, cursor movement, links).
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)
# Box-drawing borders (U+2500-U+257F) that rich-click draws around CLI errors.
_BOX_BORDER_RE = re.compile(r"^[\s\u2500-\u257f]+|[\s\u2500-\u257f]+$")


def _mineru_output_tail(lines: Iterable[Any]) -> List[str]:
    """
    Clean and bound the last lines of MinerU output for an error message.

    ANSI escape sequences and leading/trailing box-drawing borders are
    removed, lines left empty are dropped, and at most
    ``_MINERU_OUTPUT_TAIL_LINES`` lines / ``_MINERU_OUTPUT_TAIL_CHARS``
    characters from the end are kept.
    """
    cleaned = []
    for line in lines:
        text = _BOX_BORDER_RE.sub("", _ANSI_ESCAPE_RE.sub("", str(line)))
        if text:
            cleaned.append(text)
    tail = cleaned[-_MINERU_OUTPUT_TAIL_LINES:]
    while tail and sum(len(line) + 1 for line in tail) > _MINERU_OUTPUT_TAIL_CHARS:
        if len(tail) == 1:
            # Keep the end of a single over-long line.
            tail[0] = tail[0][-_MINERU_OUTPUT_TAIL_CHARS:]
            break
        tail.pop(0)
    return tail


def _format_mineru_output(
    stderr_lines: Iterable[Any], stdout_lines: Iterable[Any]
) -> Optional[str]:
    """
    Quote the end of MinerU's stderr, or of its stdout when stderr is empty.

    Returns:
        Optional[str]: A labelled, bounded excerpt, or None if MinerU printed
        nothing usable
    """
    for stream, lines in (("stderr", stderr_lines), ("stdout", stdout_lines)):
        tail = _mineru_output_tail(lines)
        if tail:
            return f"Last {len(tail)} line(s) of MinerU {stream}:\n" + "\n".join(tail)
    return None


# A dotted version number not glued to a preceding word or number (so the
# "3.12" in "python3.12" is not read as a version).
_VERSION_RE = re.compile(r"(?<![\w.])v?(\d+)\.(\d+)(?:\.(\d+))?")


def _parse_mineru_version(output: str) -> Optional[Tuple[str, int]]:
    """
    Read MinerU's version from ``mineru --version`` output.

    MinerU 3.x prints ``mineru, version 3.4.5``; 4.x prints
    ``MinerU version: 4.0.12`` (the label is localized, e.g.
    ``MinerU 版本: 4.0.12``) followed by a ``Python version: ...`` line.
    Only a version on a line naming MinerU counts, or output consisting of a
    bare version number.

    Returns:
        Optional[Tuple[str, int]]: The version text and its major number, or
        None if the output does not state MinerU's version recognisably
    """
    candidates = [line for line in output.splitlines() if "mineru" in line.lower()]
    stripped = output.strip()
    if not candidates and re.fullmatch(r"v?\d+\.\d+\S*", stripped):
        candidates = [stripped]
    for line in candidates:
        match = _VERSION_RE.search(line)
        if match:
            return match.group(0).lstrip("v"), int(match.group(1))
    return None


def _installed_mineru_version() -> Optional[str]:
    """Return the MinerU distribution version installed for this Python, if any."""
    try:
        return importlib.metadata.version("mineru")
    except importlib.metadata.PackageNotFoundError:
        return None


def _describe_unsupported_mineru(version: str) -> str:
    """
    Explain why the ``mineru`` on PATH (MinerU 4.0 or later) cannot be used.

    Names the executable, because it can belong to another environment than
    the running Python (an unactivated venv, a Jupyter kernel): when this
    Python has a supported MinerU of its own, the fix is PATH, not pip.
    """
    executable = shutil.which("mineru") or "mineru"
    message = (
        f"MinerU {version} ({executable}) is installed, but RAG-Anything does "
        "not support MinerU 4.0 or later yet: MinerU 4.0 replaced the "
        "`mineru -p <input> -o <output>` command line RAG-Anything drives "
        "with subcommands that only produce Markdown. "
    )
    own_version = _installed_mineru_version()
    own = _parse_mineru_version(own_version) if own_version else None
    if own is not None and own[1] < _MINERU_FIRST_UNSUPPORTED_MAJOR:
        return message + (
            f"This Python ({sys.executable}) has MinerU {own[0]} installed, "
            "but the `mineru` command found on PATH belongs to another "
            "environment. Activate this Python's environment, or put "
            f"{sysconfig.get_path('scripts')} first on PATH, so that its own "
            "`mineru` is used."
        )
    return message + _mineru_install_advice()


def _describe_mineru_version_failure(error: subprocess.CalledProcessError) -> str:
    """
    Explain a ``mineru --version`` that exited non-zero, quoting MinerU's
    last line of output (typically the exception that stopped it).
    """
    output = "\n".join(str(stream) for stream in (error.stderr, error.stdout) if stream)
    tail = _mineru_output_tail(output.splitlines())
    message = f"`mineru --version` failed with exit code {error.returncode}"
    message += f": {tail[-1]}" if tail else "."
    if "cannot open shared object file" in output:
        return message + (
            " MinerU 3.x needs system libraries (for OpenCV) that minimal "
            "Linux and Docker images lack. On Debian or Ubuntu, install them "
            "with: apt-get update && apt-get install -y --no-install-recommends "
            "libgl1 libglib2.0-0"
        )
    return message + " Run `mineru --version` to see MinerU's full error."


def _diagnose_mineru_failure(error_msg: Any) -> Optional[str]:
    """
    Match MinerU's captured error output against known failure signatures.

    Args:
        error_msg: The error output collected from MinerU (a list of lines or a string)

    Returns:
        Optional[str]: Remediation advice, or None if the failure is not recognized
    """
    if isinstance(error_msg, (list, tuple)):
        haystack = "\n".join(str(line) for line in error_msg)
    else:
        haystack = str(error_msg)

    for signature, hint in _MINERU_KNOWN_FAILURES:
        if signature in haystack:
            return hint
    return None


class MineruExecutionError(Exception):
    """catch mineru error"""

    def __init__(
        self,
        return_code,
        error_msg,
        hint: Optional[str] = None,
        output: Optional[str] = None,
    ):
        self.return_code = return_code
        self.error_msg = error_msg
        # The end of MinerU's own output (see _format_mineru_output). error_msg
        # holds only stderr lines mentioning "error", which for a multi-line
        # CLI error is just its first line.
        self.output = output
        if hint is None:
            # Recognize known dependency/environment failures so that users get
            # an actionable message instead of a raw MinerU traceback line.
            haystack = (
                list(error_msg) if isinstance(error_msg, (list, tuple)) else [error_msg]
            )
            if output:
                haystack.append(output)
            hint = _diagnose_mineru_failure(haystack)
        self.hint = hint
        message = f"Mineru command failed with return code {return_code}: {error_msg}"
        if output:
            message = f"{message}\n\n{output}"
        if self.hint:
            message = f"{message}\n\n{self.hint}"
        super().__init__(message)


# HTML is accepted only by parsers with a native HTML entry point
# (``parse_html``, i.e. Docling). The others could only read it by converting
# it to PDF with LibreOffice, which fetches the remote URLs and embeds the
# local files the page references. HTML is recognised by suffix only.
HTML_FILE_EXTENSIONS = frozenset({".html", ".htm", ".xhtml"})


def html_requires_docling_error(file_path: Union[str, Path]) -> ValueError:
    """Build the error raised when HTML reaches a parser without parse_html."""
    return ValueError(
        f"HTML input ({Path(file_path).name}) requires a parser with native "
        "HTML support (parse_html), such as Docling (pip install docling): "
        "select it with RAGAnythingConfig(parser='docling') or the "
        "PARSER=docling environment variable (CLI: --parser docling). HTML is "
        "not converted to PDF with LibreOffice, because that conversion "
        "fetches remote URLs and embeds local files referenced by the page."
    )


class Parser:
    """
    Base class for document parsing utilities.

    Defines common functionality and constants for parsing different document types.
    """

    # Define common file formats
    OFFICE_FORMATS = {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"}
    IMAGE_FORMATS = {".png", ".jpeg", ".jpg", ".bmp", ".tiff", ".tif", ".gif", ".webp"}
    TEXT_FORMATS = {".txt", ".md"}

    # Class-level logger
    logger = logging.getLogger(__name__)

    # Why the last check_installation() call failed, when the parser can say
    # more than "not installed" (e.g. an unsupported MinerU version).
    installation_error: Optional[str] = None

    @staticmethod
    def _is_url(path: str) -> bool:
        """Check if the path is a URL."""
        try:
            result = urllib.parse.urlparse(str(path))
            return all([result.scheme, result.netloc])
        except ValueError:
            return False

    def _download_file(self, url: str) -> Path:
        """
        Download a file from a URL to a temporary file.
        Attempts to preserve the file extension from the URL or Content-Type header.
        """
        tmp_path = None
        response = None
        try:
            self.logger.info(f"Downloading file from URL: {url}")

            # Parse URL to get path and extension
            parsed_url = urllib.parse.urlparse(url)
            # Decode the final URL segment, not the request URL or its query.
            segment = parsed_url.path.rsplit("/", 1)[-1]
            filename = urllib.parse.unquote(segment)
            path = Path(segment if any(c in filename for c in "/\\\0") else filename)
            suffix = path.suffix if path.suffix else ""

            # Create request with User-Agent to avoid 403 Forbidden from some sites
            req = urllib.request.Request(
                url,
                data=None,
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.114 Safari/537.36"
                },
            )

            # Open connection to get headers (with an explicit timeout to prevent hanging)
            response = urllib.request.urlopen(req, timeout=30)

            # If no extension in URL, try Content-Type header
            if not suffix:
                content_type = (
                    response.headers.get("Content-Type", "").split(";")[0].strip()
                )
                if content_type:
                    import mimetypes

                    guessed_ext = mimetypes.guess_extension(content_type)
                    if guessed_ext:
                        suffix = guessed_ext
                        self.logger.info(
                            f"Inferred file extension '{suffix}' from Content-Type: {content_type}"
                        )

            # Create a temporary file with the correct extension
            fd, tmp_path = tempfile.mkstemp(suffix=suffix)
            os.close(fd)
            tmp_path = Path(tmp_path)

            # Download the file content
            with open(tmp_path, "wb") as out_file:
                shutil.copyfileobj(response, out_file)

            self.logger.info(
                f"Downloaded to temporary file: {tmp_path} ({tmp_path.stat().st_size} bytes)"
            )
            return tmp_path

        except Exception as e:
            # Clean up temp file if it was created
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                    self.logger.debug(
                        f"Cleaned up temporary file after failed download: {tmp_path}"
                    )
                except Exception as cleanup_error:
                    self.logger.warning(
                        f"Failed to clean up temp file {tmp_path}: {cleanup_error}"
                    )

            self.logger.error(f"Failed to download file from {url}: {e}")
            raise RuntimeError(f"Failed to download file from {url}: {e}")
        finally:
            if response:
                response.close()

    def __init__(self) -> None:
        """Initialize the base parser."""
        pass

    @staticmethod
    def _unique_output_dir(
        base_dir: Union[str, Path], file_path: Union[str, Path]
    ) -> Path:
        """Create a unique output subdirectory for a file to prevent same-name collisions.

        When multiple files share the same name (e.g. dir1/paper.pdf and dir2/paper.pdf),
        their parser output would collide in the same output directory. This creates a
        unique subdirectory by appending a short hash of the file's absolute path. (Fixes #51)

        Args:
            base_dir: The base output directory
            file_path: Path to the input file

        Returns:
            Path like base_dir/paper_a1b2c3d4/ unique per absolute file path.
        """
        return parser_output_dir(Path(base_dir), Path(file_path))

    @classmethod
    def _libreoffice_command_candidates(cls) -> List[str]:
        """Return LibreOffice executable candidates for office conversion.

        On Windows the ``libreoffice``/``soffice`` commands are frequently not
        on PATH even when LibreOffice is installed, so we also probe the
        ``.exe`` names and the standard ``Program Files`` install locations.
        """
        command_names = ["libreoffice", "soffice"]
        candidates: List[str] = []

        for command_name in command_names:
            resolved = shutil.which(command_name)
            if resolved:
                candidates.append(resolved)
            candidates.append(command_name)

        if _IS_WINDOWS:
            for command_name in ["soffice.exe", "libreoffice.exe"]:
                resolved = shutil.which(command_name)
                if resolved:
                    candidates.append(resolved)
                candidates.append(command_name)

            for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
                program_files = os.environ.get(env_name)
                if not program_files:
                    continue

                libreoffice_program = Path(program_files) / "LibreOffice" / "program"
                for exe_name in ("soffice.exe", "libreoffice.exe"):
                    exe_path = libreoffice_program / exe_name
                    if exe_path.exists():
                        candidates.append(str(exe_path))

        deduped: List[str] = []
        seen = set()
        for candidate in candidates:
            normalized = os.path.normcase(candidate)
            if normalized not in seen:
                seen.add(normalized)
                deduped.append(candidate)

        return deduped

    @classmethod
    def convert_office_to_pdf(
        cls, doc_path: Union[str, Path], output_dir: Optional[str] = None
    ) -> Path:
        """
        Convert Office document (.doc, .docx, .ppt, .pptx, .xls, .xlsx) to PDF.
        Requires LibreOffice to be installed.

        The PDF is written to a subdirectory unique to the document's resolved
        path, so same-named documents from different folders do not overwrite
        each other: ``<output_dir>/<stem>_<hash>/<stem>.pdf``, or
        ``<document dir>/libreoffice_output/<stem>_<hash>/<stem>.pdf`` without
        ``output_dir``, where ``<hash>`` is the first 8 hex digits of the MD5
        of that path (see ``_unique_output_dir``).

        Args:
            doc_path: Path to the Office document file
            output_dir: Base output directory; the PDF lands in a per-document
                subdirectory of it (see above)

        Returns:
            Path to the generated PDF file
        """
        try:
            # Convert to Path object for easier handling
            doc_path = Path(doc_path)
            if doc_path.suffix.lower() in HTML_FILE_EXTENSIONS:
                raise html_requires_docling_error(doc_path)
            if not doc_path.exists():
                raise FileNotFoundError(f"Office document does not exist: {doc_path}")

            name_without_suff = doc_path.stem

            # Prepare output directory
            if output_dir:
                base_output_dir = Path(output_dir)
            else:
                base_output_dir = doc_path.parent / "libreoffice_output"
            # Parallel conversions of same-stem documents must not overwrite
            # one another before the resulting PDFs are parsed.
            base_output_dir = cls._unique_output_dir(base_output_dir, doc_path)

            base_output_dir.mkdir(parents=True, exist_ok=True)

            # Create temporary directory for PDF conversion
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir)

                # Convert to PDF using LibreOffice
                cls.logger.info(
                    f"Converting {doc_path.name} to PDF using LibreOffice..."
                )

                # Try LibreOffice commands in order of preference, including
                # Windows .exe names and standard install locations.
                commands_to_try = cls._libreoffice_command_candidates()

                conversion_successful = False
                timed_out_cmd = None
                last_cmd = commands_to_try[-1]
                for cmd in commands_to_try:
                    is_last = cmd == last_cmd
                    try:
                        convert_cmd = [
                            cmd,
                            "--headless",
                            "--convert-to",
                            "pdf",
                            "--outdir",
                            str(temp_path),
                            str(doc_path),
                        ]

                        # Prepare conversion subprocess parameters.
                        # The timeout must cover a real deck on a busy CPU: a
                        # 7.4 MB PPTX measured 4 minutes under soffice on this
                        # host, and the previous hardcoded 60s killed it midway
                        # — after which the generic RuntimeError below claimed
                        # LibreOffice was not installed at all.
                        convert_subprocess_kwargs = {
                            "capture_output": True,
                            "text": True,
                            "timeout": int(
                                os.getenv("LIBREOFFICE_CONVERT_TIMEOUT", "600")
                            ),
                            "encoding": "utf-8",
                            "errors": "ignore",
                        }

                        # Hide console window on Windows
                        if _IS_WINDOWS:
                            convert_subprocess_kwargs["creationflags"] = (
                                subprocess.CREATE_NO_WINDOW
                            )

                        result = subprocess.run(
                            convert_cmd, **convert_subprocess_kwargs
                        )

                        if result.returncode == 0:
                            conversion_successful = True
                            cls.logger.info(
                                f"Successfully converted {doc_path.name} to PDF using {cmd}"
                            )
                            break
                        else:
                            cls.logger.warning(
                                f"LibreOffice command '{cmd}' failed: {result.stderr}"
                            )
                    except FileNotFoundError:
                        # Only warn when all candidates are exhausted; otherwise
                        # log at debug level so that the normal fallback from
                        # 'libreoffice' → 'soffice' does not surface a spurious
                        # WARNING to users whose system only has 'soffice'.
                        if is_last:
                            cls.logger.warning(f"LibreOffice command '{cmd}' not found")
                        else:
                            cls.logger.debug(
                                f"LibreOffice command '{cmd}' not found, "
                                f"trying next candidate"
                            )
                    except subprocess.TimeoutExpired:
                        # Recorded, not just logged: "timed out" and "not
                        # installed" need different fixes, and the final error
                        # must say which happened.
                        timed_out_cmd = cmd
                        cls.logger.warning(f"LibreOffice command '{cmd}' timed out")
                    except Exception as e:
                        cls.logger.error(
                            f"LibreOffice command '{cmd}' failed with exception: {e}"
                        )

                if not conversion_successful:
                    if timed_out_cmd is not None:
                        raise RuntimeError(
                            f"LibreOffice conversion of {doc_path.name} timed out after "
                            f"{convert_subprocess_kwargs['timeout']}s. LibreOffice IS "
                            f"installed ('{timed_out_cmd}' started); the document is "
                            "large or the host is busy. Raise LIBREOFFICE_CONVERT_TIMEOUT "
                            "or convert the document to PDF manually."
                        )
                    raise RuntimeError(
                        f"LibreOffice conversion failed for {doc_path.name}. "
                        f"Please ensure LibreOffice is installed:\n"
                        "- Windows: Download from https://www.libreoffice.org/download/download/\n"
                        "- macOS: brew install --cask libreoffice\n"
                        "- Ubuntu/Debian: sudo apt-get install libreoffice\n"
                        "- CentOS/RHEL: sudo yum install libreoffice\n"
                        "Alternatively, convert the document to PDF manually."
                    )

                # Find the generated PDF
                pdf_files = list(temp_path.glob("*.pdf"))
                if not pdf_files:
                    raise RuntimeError(
                        f"PDF conversion failed for {doc_path.name} - no PDF file generated. "
                        f"Please check LibreOffice installation or try manual conversion."
                    )

                pdf_path = pdf_files[0]
                cls.logger.info(
                    f"Generated PDF: {pdf_path.name} ({pdf_path.stat().st_size} bytes)"
                )

                # Validate the generated PDF
                if pdf_path.stat().st_size < 100:  # Very small file, likely empty
                    raise RuntimeError(
                        "Generated PDF appears to be empty or corrupted. "
                        "Original file may have issues or LibreOffice conversion failed."
                    )

                # Copy PDF to final output directory
                final_pdf_path = base_output_dir / f"{name_without_suff}.pdf"
                import shutil

                shutil.copy2(pdf_path, final_pdf_path)

                return final_pdf_path

        except Exception as e:
            cls.logger.error(f"Error in convert_office_to_pdf: {str(e)}")
            raise

    @classmethod
    def convert_text_to_pdf(
        cls, text_path: Union[str, Path], output_dir: Optional[str] = None
    ) -> Path:
        """
        Convert text file (.txt, .md) to PDF using ReportLab with full markdown support.

        Args:
            text_path: Path to the text file
            output_dir: Output directory for the PDF file

        Returns:
            Path to the generated PDF file
        """
        try:
            text_path = Path(text_path)
            if not text_path.exists():
                raise FileNotFoundError(f"Text file does not exist: {text_path}")

            # Supported text formats
            supported_text_formats = {".txt", ".md"}
            if text_path.suffix.lower() not in supported_text_formats:
                raise ValueError(f"Unsupported text format: {text_path.suffix}")

            # Read the text content
            text_content = cls._read_text_with_fallback(text_path)

            # Prepare output directory
            if output_dir:
                base_output_dir = Path(output_dir)
            else:
                base_output_dir = text_path.parent / "reportlab_output"

            base_output_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = base_output_dir / f"{text_path.stem}.pdf"

            # Convert text to PDF
            cls.logger.info(f"Converting {text_path.name} to PDF...")

            try:
                from reportlab.lib.pagesizes import A4
                from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
                from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
                from reportlab.lib.units import inch
                from reportlab.pdfbase import pdfmetrics
                from reportlab.pdfbase.ttfonts import TTFont

                support_chinese = True
                try:
                    if "WenQuanYi" not in pdfmetrics.getRegisteredFontNames():
                        if not Path(
                            "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc"
                        ).exists():
                            support_chinese = False
                            cls.logger.warning(
                                "WenQuanYi font not found at /usr/share/fonts/wqy-microhei/wqy-microhei.ttc. Chinese characters may not render correctly."
                            )
                        else:
                            pdfmetrics.registerFont(
                                TTFont(
                                    "WenQuanYi",
                                    "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
                                )
                            )
                except Exception as e:
                    support_chinese = False
                    cls.logger.warning(
                        f"Failed to register WenQuanYi font: {e}. Chinese characters may not render correctly."
                    )

                # Create PDF document
                doc = SimpleDocTemplate(
                    str(pdf_path),
                    pagesize=A4,
                    leftMargin=inch,
                    rightMargin=inch,
                    topMargin=inch,
                    bottomMargin=inch,
                )

                # Get styles
                styles = getSampleStyleSheet()
                normal_style = styles["Normal"]
                heading_style = styles["Heading1"]
                if support_chinese:
                    normal_style.fontName = "WenQuanYi"
                    heading_style.fontName = "WenQuanYi"

                # Try to register a font that supports Chinese characters
                # UnicodeCIDFont only supports specific CID font names:
                #   STSong-Light (Chinese), MSung-Light (Chinese Traditional),
                #   HeiseiMin-W3 / HeiseiKakuGo-W5 (Japanese),
                #   HYSMyeongJo-Medium (Korean)
                # System font names like "SimSun", "SimHei", "STHeiti" are
                # NOT valid CID names and silently fail (#24).
                try:
                    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

                    # STSong-Light is the standard CID font for Simplified
                    # Chinese and works cross-platform (reportlab ships the
                    # required CID resources internally).
                    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
                    if not support_chinese:
                        normal_style.fontName = "STSong-Light"
                        heading_style.fontName = "STSong-Light"
                except Exception:
                    pass  # Use default fonts if Chinese font setup fails

                # Build content
                story = []

                # Handle markdown or plain text
                if text_path.suffix.lower() == ".md":
                    # ReportLab Paragraph requires escaped markup; reuse inline helper.
                    lines = text_content.split("\n")
                    for line in lines:
                        line = line.strip()
                        if not line:
                            story.append(Spacer(1, 12))
                            continue

                        # Headers
                        if line.startswith("#"):
                            level = len(line) - len(line.lstrip("#"))
                            header_text = line.lstrip("#").strip()
                            if header_text:
                                header_style = ParagraphStyle(
                                    name=f"Heading{level}",
                                    parent=heading_style,
                                    fontSize=max(16 - level, 10),
                                    spaceAfter=8,
                                    spaceBefore=16 if level <= 2 else 12,
                                )
                                story.append(
                                    Paragraph(
                                        cls._process_inline_markdown(header_text),
                                        header_style,
                                    )
                                )
                        else:
                            # Regular text
                            story.append(
                                Paragraph(
                                    cls._process_inline_markdown(line), normal_style
                                )
                            )
                            story.append(Spacer(1, 6))
                else:
                    # Handle plain text files (.txt)
                    cls.logger.info(
                        f"Processing plain text file with {len(text_content)} characters..."
                    )

                    # Split text into lines and process each line
                    lines = text_content.split("\n")
                    line_count = 0

                    for line in lines:
                        line = line.rstrip()
                        line_count += 1

                        # Empty lines
                        if not line.strip():
                            story.append(Spacer(1, 6))
                            continue

                        # Regular text lines
                        # Escape special characters for ReportLab
                        safe_line = (
                            line.replace("&", "&amp;")
                            .replace("<", "&lt;")
                            .replace(">", "&gt;")
                        )

                        # Create paragraph
                        story.append(Paragraph(safe_line, normal_style))
                        story.append(Spacer(1, 3))

                    cls.logger.info(f"Added {line_count} lines to PDF")

                    # If no content was added, add a placeholder
                    if not story:
                        story.append(Paragraph("(Empty text file)", normal_style))

                # Build PDF
                doc.build(story)
                cls.logger.info(
                    f"Successfully converted {text_path.name} to PDF ({pdf_path.stat().st_size / 1024:.1f} KB)"
                )

            except ImportError:
                raise RuntimeError(
                    "reportlab is required for text-to-PDF conversion. "
                    "Please install it using: pip install reportlab"
                )
            except Exception as e:
                raise RuntimeError(
                    f"Failed to convert text file {text_path.name} to PDF: {str(e)}"
                )

            # Validate the generated PDF
            if not pdf_path.exists() or pdf_path.stat().st_size < 100:
                raise RuntimeError(
                    f"PDF conversion failed for {text_path.name} - generated PDF is empty or corrupted."
                )

            return pdf_path

        except Exception as e:
            cls.logger.error(f"Error in convert_text_to_pdf: {str(e)}")
            raise

    @classmethod
    def _process_inline_markdown(cls, text: str) -> str:
        """
        Process inline markdown formatting (bold, italic, code, links)

        Args:
            text: Raw text with markdown formatting

        Returns:
            Text with ReportLab markup
        """
        import re

        # Escape special characters for ReportLab
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        # Bold text: **text** or __text__
        text = re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", text)
        text = re.sub(r"__(.*?)__", r"<b>\1</b>", text)

        # Italic text: *text* or _text_ (but not in the middle of words)
        text = re.sub(r"(?<!\w)\*([^*\n]+?)\*(?!\w)", r"<i>\1</i>", text)
        text = re.sub(r"(?<!\w)_([^_\n]+?)_(?!\w)", r"<i>\1</i>", text)

        # Inline code: `code`
        text = re.sub(
            r"`([^`]+?)`",
            r'<font name="Courier" size="9" color="darkred">\1</font>',
            text,
        )

        # Links: [text](url) - convert to text with URL annotation
        def link_replacer(match):
            link_text = match.group(1)
            url = match.group(2).replace('"', "&quot;")
            return f'<link href="{url}" color="blue"><u>{link_text}</u></link>'

        text = re.sub(r"\[([^\]]+?)\]\(([^)]+?)\)", link_replacer, text)

        # Strikethrough: ~~text~~
        text = re.sub(r"~~(.*?)~~", r"<strike>\1</strike>", text)

        return text

    @classmethod
    def _read_text_with_fallback(cls, text_path: Path) -> str:
        """
        Read a text file, trying UTF-8 first and falling back to common
        legacy encodings. utf-8-sig also strips a UTF-8 BOM if present.
        UTF-32 and UTF-16 BOMs select their codecs instead. Check UTF-32
        first because its little-endian BOM starts with the UTF-16 BOM.
        """
        with open(text_path, "rb") as f:
            prefix = f.read(4)
        if prefix in (codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE):
            encoding = "utf-32"
        elif prefix.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            encoding = "utf-16"
        else:
            encoding = "utf-8-sig"
        try:
            with open(text_path, "r", encoding=encoding) as f:
                return f.read()
        except UnicodeDecodeError:
            fallback_encodings = ["gbk", "cp1252", "latin-1"]
            if prefix == codecs.BOM_UTF32_LE:
                # A UTF-16 LE file starting with NUL has the same prefix.
                # Keep its previous decoding when the UTF-32 payload is invalid.
                fallback_encodings.insert(0, "utf-16")
            # latin-1 maps every byte, so it has to come last: tried before
            # cp1252, it would turn cp1252's quotes, dashes and euro sign
            # into C1 control characters.
            for encoding in fallback_encodings:
                try:
                    with open(text_path, "r", encoding=encoding) as f:
                        content = f.read()
                    cls.logger.info(f"Successfully read file with {encoding} encoding")
                    return content
                except UnicodeDecodeError:
                    continue
            raise RuntimeError(
                f"Could not decode text file {text_path.name} with any supported encoding"
            )

    # The destination is either <angle-bracketed>, where it may contain spaces and
    # parentheses (`<Screenshot (1).png>`), or bare, where parentheses must be
    # balanced one level deep (`image(1).png`), as CommonMark allows. An optional
    # "title" may follow either form.
    # Alt text is kept to one line: the scanner below runs on multi-line
    # paragraphs while replacement works per line, so a match crossing a
    # newline would skip a real image on the next line, and an unbounded
    # alt group made scanning quadratic on lines with an unclosed '['.
    # Keep one level of balanced brackets in labels such as "Latency [ms]".
    # Consume escapes as pairs so an escaped ']' cannot close the label.
    _MD_IMAGE_RE = re.compile(
        r"!\[((?:[^\[\]\\\n]|\\[^\n]|\[(?:[^\[\]\\\n]|\\[^\n])*\])*)"
        r"\]\((\s*<[^>\n]*>[^()\n]*|(?:[^()\n]|\([^()\n]*\))*)\)"
    )

    @classmethod
    def _markdown_image_matches(cls, text: str) -> Iterator["re.Match[str]"]:
        """Find image references outside escaped punctuation and code spans."""
        backticks: Dict[int, List[int]] = {}
        for marker in re.finditer(r"`+", text):
            backticks.setdefault(len(marker.group()), []).append(marker.start())

        # Jump between candidate images and the escapes/code spans before them
        # instead of stepping one character at a time. A pending search result
        # stays valid while the cursor has not moved past its start.
        image_re = cls._MD_IMAGE_RE
        special_re = re.compile(r"\\|`+")
        match = image_re.search(text)
        special = special_re.search(text)
        while match is not None:
            if special is None or special.start() > match.start():
                yield match
                cursor = match.end()
                match = image_re.search(text, cursor)
                if special is not None and special.start() < cursor:
                    special = special_re.search(text, cursor)
                continue
            if special.group() == "\\":
                cursor = special.start() + 2
            else:
                length = len(special.group())
                closers = backticks.get(length, [])
                closing_index = bisect_left(closers, special.end())
                # Unmatched backticks are literal text, not an open code span.
                cursor = (
                    closers[closing_index] + length
                    if closing_index < len(closers)
                    else special.end()
                )
            if match.start() < cursor:
                match = image_re.search(text, cursor)
            special = special_re.search(text, cursor)

    @classmethod
    def _resolve_md_image(
        cls, target: str, source_dir: Optional[Path]
    ) -> Optional[Tuple[str, List[str]]]:
        """Resolve one markdown image target to (img_path, extra_captions).

        Returns None when the reference cannot become an image block — a URL,
        a missing file, an unreadable target, or a file that is not an image
        (see :meth:`_is_image_file`) — in which case the literal markdown text
        is preserved, matching what the old PDF round trip produced (it
        rendered the syntax as plain text and embedded nothing).
        """
        inner = target.strip()
        captions: List[str] = []
        # Optional titles may use double quotes, single quotes, or parentheses.
        title = re.search(
            r"""\s+("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\([^()]*\))$""",
            inner,
        )
        if title:
            raw_title = title.group(1)
            caption = raw_title[1:-1]
            if raw_title.startswith(('"', "'")):
                caption = re.sub(r"""\\(["'\\])""", r"\1", caption)
            captions.append(caption)
            inner = inner[: title.start()].strip()
        # angle-bracketed targets: ![alt](<path with spaces>)
        if inner.startswith("<") and inner.endswith(">"):
            inner = inner[1:-1].strip()
        if not inner or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", inner):
            return None
        # Decode URL escapes once ('+' is a literal character in URL paths),
        # but fall back to the verbatim target when the decoded form does not
        # exist: a file literally named "a%2Bb.png" referenced verbatim must
        # keep resolving, as it did before decoding was introduced.
        decoded = urllib.parse.unquote(inner)
        candidates = [decoded] if decoded == inner else [decoded, inner]
        # Prefer existing literal filenames such as figure#1.png. For a URL
        # suffix, split before decoding so %23 remains part of the filename.
        local_path = inner.partition("#")[0].partition("?")[0]
        if local_path and local_path != inner:
            candidates.append(urllib.parse.unquote(local_path))
            if candidates[-1] != local_path:
                candidates.append(local_path)
        for candidate in candidates:
            path = Path(candidate)
            if not path.is_absolute():
                if source_dir is None:
                    return None
                path = source_dir / path
            try:
                if path.is_file() and cls._is_image_file(path):
                    return str(path.resolve()), captions
            except OSError:
                continue
        return None

    @classmethod
    def _is_image_file(cls, path: Path) -> bool:
        """Whether ``path`` is an image by both extension and content.

        An image block's file is base64-encoded and sent to the vision model,
        so a markdown reference to any other file (``![x](/etc/hosts)``, a
        key or config renamed ``.png``) must not become one.
        """
        if path.suffix.lower() not in cls.IMAGE_FORMATS:
            return False
        with open(path, "rb") as handle:
            return looks_like_image(handle.read(SIGNATURE_BYTES))

    @classmethod
    def _tiff_page_frames(cls, img: "Image.Image") -> List[int]:
        """Return the frames of an open image that hold document pages.

        Scanners and fax servers store one page per TIFF frame. Frames marked
        as a reduced-resolution copy or a transparency mask of another frame
        are not pages, nor are the frames of other formats (animated GIF/WebP).
        """
        from PIL import Image

        if img.format != "TIFF":
            return [0]
        pages: List[int] = []
        frame = 0
        while True:
            try:
                img.seek(frame)
            except EOFError:
                break
            except Image.DecompressionBombError:
                raise
            except Exception as e:
                # Pillow raises various errors for a damaged frame directory.
                # Keep the readable pages, e.g. of a single-page scan whose
                # last "next frame" offset is garbage.
                cls.logger.warning(f"Could not read TIFF frame {frame + 1}: {e}")
                break
            # NewSubfileType (254) is a bit field: 1 = reduced resolution,
            # 4 = transparency mask. The older SubfileType (255) uses 2 for
            # reduced resolution.
            new_type = img.tag_v2.get(254)
            if not (
                (isinstance(new_type, int) and new_type & 0b101)
                or img.tag_v2.get(255) == 2
            ):
                pages.append(frame)
            frame += 1
        return pages or [0]

    @staticmethod
    def _seek_tiff_page(img: "Image.Image", frame: int) -> None:
        """Select a TIFF frame without the palette of the previous one.

        Before 13.0, Pillow keeps the last palette on frames that have none,
        which recolours grayscale pages and makes other modes fail to load.
        """
        img.seek(frame)
        if img.mode not in ("P", "PA"):
            img.palette = None

    @classmethod
    def _load_tiff_page(cls, img: "Image.Image", frame: int, number: int) -> None:
        """Load one page of a TIFF, naming the page if its data is damaged."""
        try:
            cls._seek_tiff_page(img, frame)
            img.load()
        except Exception as e:
            raise RuntimeError(f"page {number} cannot be read: {e}") from e

    @classmethod
    def _text_to_content_blocks(
        cls,
        text_content: str,
        is_markdown: bool,
        source_dir: Optional[Path] = None,
    ) -> List[Dict[str, Any]]:
        """
        Split raw text into MinerU-style content blocks.

        Paragraphs are delimited by blank lines; in markdown, an ATX heading
        (`# ...`) becomes its own block carrying `text_level`, and an inline
        image reference (``![alt](path)``) whose target is a local image file
        (image extension and image content) becomes an image block shaped
        exactly like MinerU's (``img_path``/``img_caption``/``img_footnote``/
        ``page_idx``), so it flows into the same multimodal pipeline as images
        extracted from PDFs. URLs, missing files and non-image files stay
        literal text. Fenced code blocks (``` or ~~~), inline code, and
        escaped image references stay literal.
        """
        # Normalize line endings up front so CRLF/CR input behaves the same
        # as LF however the text arrived (text-mode file reads translate
        # these already; raw strings passed directly have not been).
        lines = text_content.replace("\r\n", "\n").replace("\r", "\n").split("\n")

        blocks: List[Dict[str, Any]] = []
        paragraph: List[str] = []
        pending_images: List[Dict[str, Any]] = []

        def flush() -> None:
            if paragraph:
                blocks.append(
                    {"type": "text", "text": "\n".join(paragraph), "page_idx": 0}
                )
                paragraph.clear()
            if pending_images:
                blocks.extend(pending_images)
                pending_images.clear()

        in_fence = False
        fence_marker = ""
        inline_end = 0
        inline_offset = 0
        image_starts: set[int] = set()
        # A backtick fence's info string cannot contain a backtick, so a line
        # like ```cmd``` is inline code, not an opening fence (CommonMark).
        fence_re = re.compile(r"^(`{3,}(?=[^`]*$)|~{3,})")
        heading_re = re.compile(r"^(#{1,6})(\s+\S.*)$")
        block_start_re = re.compile(r"^(?:#{1,6}\s+|`{3,}(?=[^`]*$)|~{3,})")
        for index, line in enumerate(lines):
            stripped = line.strip()
            if is_markdown:
                fence = (
                    fence_re.match(stripped)
                    if stripped.startswith(("```", "~~~"))
                    else None
                )
                if fence:
                    if not in_fence:
                        in_fence = True
                        fence_marker = fence.group(1)
                    elif (
                        stripped.startswith(fence_marker) and stripped == fence.group()
                    ):
                        # A closer must use the same marker, be at least as long,
                        # and have no trailing info string or other content.
                        in_fence = False
                    paragraph.append(line.rstrip())
                    continue
                if in_fence:
                    paragraph.append(line.rstrip())
                    continue
            if not stripped:
                flush()
                continue
            if is_markdown:
                heading = (
                    heading_re.match(line.lstrip())
                    if stripped.startswith("#")
                    else None
                )
                if heading:
                    flush()
                    # Closing ATX markers must be separated by spaces or tabs.
                    heading_text = re.sub(
                        r"[ \t]#+[ \t]*$", "", heading.group(2)
                    ).strip()
                    if not heading_text:
                        continue
                    blocks.append(
                        {
                            "type": "text",
                            "text": heading_text,
                            "text_level": len(heading.group(1)),
                            "page_idx": 0,
                        }
                    )
                    continue
                if index >= inline_end:
                    # Code spans may wrap across lines, but not block boundaries.
                    inline_end = index + 1
                    while inline_end < len(lines):
                        following = lines[inline_end].strip()
                        if not following or (
                            following[0] in "#`~" and block_start_re.match(following)
                        ):
                            break
                        inline_end += 1
                    inline_text = "\n".join(lines[index:inline_end])
                    image_starts = {
                        match.start()
                        for match in cls._markdown_image_matches(inline_text)
                    }
                    inline_offset = 0
                offset = inline_offset + len(line) - len(line.lstrip())
                inline_offset += len(line) + 1
                if not image_starts or "![" not in stripped:
                    paragraph.append(line.rstrip())
                    continue
                matches = {
                    match.start()
                    for match in cls._MD_IMAGE_RE.finditer(stripped)
                    if offset + match.start() in image_starts
                }
                if matches:
                    # A line that is nothing but image reference(s) becomes
                    # image block(s) in place; a reference inside a sentence
                    # keeps the sentence (alt text substituted in) and emits
                    # the image block after the enclosing paragraph.
                    standalone = not cls._MD_IMAGE_RE.sub(
                        lambda match: "" if match.start() in matches else match.group(),
                        stripped,
                    ).strip()
                    line_images: List[Dict[str, Any]] = []

                    def replace(match: "re.Match[str]") -> str:
                        if match.start() not in matches:
                            return match.group()
                        alt = re.sub(r"\\([\[\]\\])", r"\1", match.group(1).strip())
                        resolved = cls._resolve_md_image(match.group(2), source_dir)
                        if resolved is None:
                            return match.group(0)  # keep literal text
                        img_path, extra = resolved
                        line_images.append(
                            {
                                "type": "image",
                                "img_path": img_path,
                                "img_caption": ([alt] if alt else []) + extra,
                                "img_footnote": [],
                                "page_idx": 0,
                            }
                        )
                        return "" if standalone else alt

                    remainder = cls._MD_IMAGE_RE.sub(replace, stripped).strip()
                    if line_images:
                        if standalone:
                            flush()
                            blocks.extend(line_images)
                            if remainder:  # unresolvable refs stay as text
                                paragraph.append(remainder)
                        else:
                            paragraph.append(remainder)
                            pending_images.extend(line_images)
                        continue
            paragraph.append(line.rstrip())
        flush()

        return blocks

    def parse_text_file(
        self,
        text_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse a plain text or markdown file directly into content blocks.

        The content is already text, so no rendering or OCR is involved:
        historically these files were rendered to PDF with ReportLab and
        re-parsed with the OCR pipeline, which was slower and exposed them
        to PDF-rendering failure modes (#24, #226, #316, #331).

        Args:
            text_path: Path to the text file (.txt, .md)
            output_dir: Accepted for signature compatibility; no artifacts
                        are written since no conversion takes place
            lang: Accepted for signature compatibility; no OCR is involved
            **kwargs: Accepted for signature compatibility

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        text_path = Path(text_path)
        if not text_path.exists():
            raise FileNotFoundError(f"Text file does not exist: {text_path}")
        if text_path.suffix.lower() not in self.TEXT_FORMATS:
            raise ValueError(f"Unsupported text format: {text_path.suffix}")

        text_content = self._read_text_with_fallback(text_path)
        return self._text_to_content_blocks(
            text_content,
            is_markdown=text_path.suffix.lower() == ".md",
            source_dir=text_path.parent,
        )

    def parse_pdf(
        self,
        pdf_path: Union[str, Path],
        output_dir: Optional[str] = None,
        method: str = "auto",
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Abstract method to parse PDF document.
        Must be implemented by subclasses.

        Args:
            pdf_path: Path to the PDF file
            output_dir: Output directory path
            method: Parsing method (auto, txt, ocr)
            lang: Document language for OCR optimization
            **kwargs: Additional parameters for parser-specific command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        raise NotImplementedError("parse_pdf must be implemented by subclasses")

    def parse_image(
        self,
        image_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Abstract method to parse image document.
        Must be implemented by subclasses.

        Note: Different parsers may support different image formats.
        Check the specific parser's documentation for supported formats.

        Args:
            image_path: Path to the image file
            output_dir: Output directory path
            lang: Document language for OCR optimization
            **kwargs: Additional parameters for parser-specific command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        raise NotImplementedError("parse_image must be implemented by subclasses")

    def parse_document(
        self,
        file_path: Union[str, Path],
        method: str = "auto",
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Abstract method to parse a document.
        Must be implemented by subclasses.

        Args:
            file_path: Path to the file to be parsed
            method: Parsing method (auto, txt, ocr)
            output_dir: Output directory path
            lang: Document language for OCR optimization
            **kwargs: Additional parameters for parser-specific command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        raise NotImplementedError("parse_document must be implemented by subclasses")

    def check_installation(self) -> bool:
        """
        Abstract method to check if the parser is properly installed.
        Must be implemented by subclasses.

        Returns:
            bool: True if installation is valid, False otherwise
        """
        raise NotImplementedError(
            "check_installation must be implemented by subclasses"
        )


class MineruParser(Parser):
    """
    MinerU 2.0 document parsing utility class

    Supports parsing PDF and image documents, converting the content into structured data
    and generating markdown and JSON output.

    Note: Office documents are no longer directly supported. Please convert them to PDF first.
    """

    __slots__ = ()

    # Class-level logger
    logger = logging.getLogger(__name__)

    def __init__(self) -> None:
        """Initialize MineruParser"""
        super().__init__()

    @classmethod
    def _prepare_image_for_mineru(cls, img: "Image.Image") -> "Image.Image":
        """Normalize image modes before writing PNG for MinerU.

        RGBA/LA/P are composited onto white using the alpha channel. LA must be
        converted to RGBA first; pasting LA without a mask drops transparency.
        """
        from PIL import Image

        if img.mode in ("RGBA", "LA", "P"):
            if img.mode in ("P", "LA"):
                img = img.convert("RGBA")
            background = Image.new("RGB", img.size, (255, 255, 255))
            background.paste(img, mask=img.split()[-1])
            return background
        if img.mode not in ("RGB", "L"):
            return img.convert("RGB")
        return img

    @classmethod
    def _write_tiff_pages_to_pdf(
        cls, img: "Image.Image", pages: List[int], pdf_path: Path
    ) -> None:
        """Write TIFF pages to a PDF as MinerU does for a single image."""
        # Pillow rewrites the page tree on every append, and holds every page
        # of a save in memory, so write a few pages at a time.
        batch_size = 8
        for start in range(0, len(pages), batch_size):
            batch = []
            for index, frame in enumerate(pages[start : start + batch_size], start):
                cls._load_tiff_page(img, frame, index + 1)
                # copy() because an L or RGB page is returned as img itself.
                batch.append(cls._prepare_image_for_mineru(img).copy())
            batch[0].save(
                pdf_path,
                "PDF",
                save_all=True,
                append_images=batch[1:],
                append=start > 0,
                resolution=200,
                quality=95,
                subsampling=0,
            )
            # Pillow leaves the batch in a reference cycle; free it now.
            for page in batch:
                page.close()

    @classmethod
    def _is_mineru_unsafe_windows_path(cls, path: Union[str, Path]) -> bool:
        if not _IS_WINDOWS:
            return False

        path = Path(path)
        path_text = str(path)
        try:
            path_text.encode("ascii")
        except UnicodeEncodeError:
            return True

        return any(
            part.endswith((" ", ".")) for part in path.parts
        ) or path.stem.endswith((" ", "."))

    @classmethod
    def _mineru_safe_path_hash(cls, path: Union[str, Path]) -> str:
        path_text = str(Path(path).resolve())
        return hashlib.md5(path_text.encode("utf-8")).hexdigest()[:10]

    @classmethod
    def _prepare_mineru_paths(
        cls,
        input_path: Union[str, Path],
        output_dir: Union[str, Path],
        hash_path: Optional[Union[str, Path]] = None,
    ) -> Tuple[Path, Path, str, Optional[Path]]:
        input_path = Path(input_path)
        output_dir = Path(output_dir)
        hash_source = Path(hash_path) if hash_path is not None else input_path

        input_is_unsafe = cls._is_mineru_unsafe_windows_path(input_path)
        output_is_unsafe = cls._is_mineru_unsafe_windows_path(output_dir)
        if not input_is_unsafe and not output_is_unsafe:
            return input_path, output_dir, input_path.stem, None

        path_hash = cls._mineru_safe_path_hash(hash_source)
        temp_dir = Path(tempfile.mkdtemp(prefix="raganything_mineru_"))

        mineru_input_path = input_path
        if input_is_unsafe:
            suffix = input_path.suffix.lower()
            mineru_input_path = temp_dir / f"input_{path_hash}{suffix}"
            shutil.copy2(input_path, mineru_input_path)

        mineru_output_dir = output_dir
        if output_is_unsafe:
            mineru_output_dir = temp_dir / f"mineru_{path_hash}"
            mineru_output_dir.mkdir(parents=True, exist_ok=True)

        return mineru_input_path, mineru_output_dir, mineru_input_path.stem, temp_dir

    @classmethod
    def _copy_mineru_output_tree(cls, source_dir: Path, target_dir: Path) -> None:
        if source_dir == target_dir:
            return

        target_dir.mkdir(parents=True, exist_ok=True)
        if not source_dir.exists():
            return

        for item in source_dir.iterdir():
            target = target_dir / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)

    @classmethod
    def _cleanup_mineru_temp_dir(cls, temp_dir: Optional[Path]) -> None:
        if temp_dir is not None and temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _stop_mineru_process(process: "subprocess.Popen[str]") -> None:
        """Stop a running MinerU command together with the server it started.

        MinerU 3.x parses in a ``mineru-api`` child that has its own process
        group. Killing only the command leaves that child running: until its
        current work is done on POSIX, and for good on Windows.
        """
        if _IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        elif signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
            # MinerU inherits this (Celery workers, background jobs of a shell
            # script) and would not react, so do not wait for it.
            process.kill()
        else:
            # As on Ctrl-C, MinerU stops its server before it exits.
            process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=_MINERU_STOP_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    @classmethod
    def _run_mineru_command(
        cls,
        input_path: Union[str, Path],
        output_dir: Union[str, Path],
        method: str = "auto",
        lang: Optional[str] = None,
        backend: Optional[str] = None,
        start_page: Optional[int] = None,
        end_page: Optional[int] = None,
        formula: bool = True,
        table: bool = True,
        device: Optional[str] = None,
        source: Optional[str] = None,
        vlm_url: Optional[str] = None,
        timeout: Optional[int] = None,
        **kwargs,
    ) -> None:
        """
        Run mineru command line tool

        Args:
            input_path: Path to input file or directory
            output_dir: Output directory path
            method: Parsing method (auto, txt, ocr)
            lang: Document language for OCR optimization
            backend: Parsing backend
            start_page: Starting page number (0-based)
            end_page: Ending page number (0-based)
            formula: Enable formula parsing
            table: Enable table parsing
            device: Inference device
            source: Model source
            vlm_url: When the backend is `vlm-http-client`, you need to specify the server_url
            timeout: Maximum seconds to wait for MinerU to complete. None means no limit.
                     Raises TimeoutError if the process does not finish within this duration.
            **kwargs: Additional parameters for subprocess (e.g., env)
        """
        cmd = [
            "mineru",
            "-p",
            str(input_path),
            "-o",
            str(output_dir),
            "-m",
            method,
        ]

        if backend:
            cmd.extend(["-b", backend])
        if source:
            cmd.extend(["--source", source])
        if lang:
            cmd.extend(["-l", lang])
        if start_page is not None:
            cmd.extend(["-s", str(start_page)])
        if end_page is not None:
            cmd.extend(["-e", str(end_page)])
        if not formula:
            cmd.extend(["-f", "false"])
        if not table:
            cmd.extend(["-t", "false"])
        if device:
            cmd.extend(["-d", device])
        if vlm_url:
            cmd.extend(["-u", vlm_url])

        # The remote server URL can include credentials.
        def redact_vlm_url(message: str) -> str:
            return message.replace(vlm_url, "<redacted>") if vlm_url else message

        logged_command = redact_vlm_url(" ".join(cmd))
        output_lines = []
        error_lines = []
        # Every stderr line (bounded), for the error message: error_lines only
        # keeps lines mentioning "error", e.g. just the top border of a
        # multi-line CLI error box.
        stderr_lines = deque(maxlen=_MINERU_OUTPUT_BUFFER_LINES)

        # Handle and validate environment variables
        custom_env = kwargs.pop("env", None)

        # Validate env if provided
        if custom_env is not None:
            if not isinstance(custom_env, dict):
                raise TypeError(
                    f"env must be a dictionary, got {type(custom_env).__name__}"
                )
            for k, v in custom_env.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    raise TypeError("env keys and values must be strings")

        # Check for unsupported arguments to fail fast
        if kwargs:
            unsupported = ", ".join(kwargs.keys())
            raise TypeError(
                f"MineruParser._run_mineru_command received unexpected keyword argument(s): {unsupported}"
            )

        try:
            # Prepare subprocess parameters to hide console window on Windows
            import threading
            from queue import Queue, Empty

            # Log the command being executed
            cls.logger.info("Executing mineru command: %s", logged_command)

            env = None
            if custom_env:
                env = os.environ.copy()
                env.update(custom_env)

            subprocess_kwargs = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "ignore",
                "bufsize": 1,  # Line buffered
                "env": env,
            }

            # Hide console window on Windows
            if _IS_WINDOWS:
                subprocess_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            # Function to read output from subprocess and add to queue
            def enqueue_output(pipe, queue, prefix):
                try:
                    for line in iter(pipe.readline, ""):
                        if line.strip():  # Only add non-empty lines
                            queue.put((prefix, redact_vlm_url(line.strip())))
                    pipe.close()
                except Exception as e:
                    queue.put((prefix, redact_vlm_url(f"Error reading {prefix}: {e}")))

            # Start subprocess
            process = subprocess.Popen(cmd, **subprocess_kwargs)

            # Create queues for stdout and stderr
            stdout_queue = Queue()
            stderr_queue = Queue()

            # Start threads to read output
            stdout_thread = threading.Thread(
                target=enqueue_output, args=(process.stdout, stdout_queue, "STDOUT")
            )
            stderr_thread = threading.Thread(
                target=enqueue_output, args=(process.stderr, stderr_queue, "STDERR")
            )

            stdout_thread.daemon = True
            stderr_thread.daemon = True
            stdout_thread.start()
            stderr_thread.start()

            # Process output in real time
            start_time = time.monotonic()

            while process.poll() is None:
                # Check stdout queue
                try:
                    while True:
                        prefix, line = stdout_queue.get_nowait()
                        output_lines.append(line)
                        # Log mineru output with INFO level, prefixed with [MinerU]
                        cls.logger.info(f"[MinerU] {line}")
                except Empty:
                    pass

                # Check stderr queue
                try:
                    while True:
                        prefix, line = stderr_queue.get_nowait()
                        stderr_lines.append(line)
                        # Log mineru errors with WARNING level
                        if "warning" in line.lower():
                            cls.logger.warning(f"[MinerU] {line}")
                        elif "error" in line.lower():
                            cls.logger.error(f"[MinerU] {line}")
                            error_message = line.split("\n")[0]
                            error_lines.append(error_message)
                        else:
                            cls.logger.info(f"[MinerU] {line}")
                except Empty:
                    pass

                # Enforce timeout — stop the process and raise if exceeded
                if timeout is not None and (time.monotonic() - start_time) > timeout:
                    cls._stop_mineru_process(process)
                    # Give reader threads a moment to drain before raising
                    stdout_thread.join(timeout=1)
                    stderr_thread.join(timeout=1)
                    raise TimeoutError(
                        f"MinerU did not finish within {timeout}s. "
                        "A long document may need a higher limit. "
                        "It can also mean a model download is stuck due to network issues: "
                        "check your internet connection or pre-download the required models."
                    )

                # Small delay to prevent busy waiting
                time.sleep(0.1)

            # Wait for readers to enqueue the last lines before draining the queues.
            stdout_thread.join(timeout=5)
            stderr_thread.join(timeout=5)

            # Process any remaining output after process completion
            try:
                while True:
                    prefix, line = stdout_queue.get_nowait()
                    output_lines.append(line)
                    cls.logger.info(f"[MinerU] {line}")
            except Empty:
                pass

            try:
                while True:
                    prefix, line = stderr_queue.get_nowait()
                    stderr_lines.append(line)
                    if "warning" in line.lower():
                        cls.logger.warning(f"[MinerU] {line}")
                    elif "error" in line.lower():
                        cls.logger.error(f"[MinerU] {line}")
                        error_message = line.split("\n")[0]
                        error_lines.append(error_message)
                    else:
                        cls.logger.info(f"[MinerU] {line}")
            except Empty:
                pass

            # Wait for process to complete and get return code
            return_code = process.wait()

            if return_code != 0 or error_lines:
                cls.logger.info("[MinerU] Command executed failed")
                hint = _diagnose_mineru_failure([*error_lines, *stderr_lines])
                if hint:
                    cls.logger.error(f"[MinerU] {hint}")
                raise MineruExecutionError(
                    return_code,
                    error_lines,
                    hint=hint,
                    output=_format_mineru_output(stderr_lines, output_lines),
                )
            else:
                cls.logger.info("[MinerU] Command executed successfully")

        except MineruExecutionError:
            raise
        except subprocess.CalledProcessError as e:
            if vlm_url:
                e.cmd = [redact_vlm_url(arg) for arg in cmd]
            cls.logger.error(f"Error running mineru subprocess command: {e}")
            cls.logger.error("Command: %s", logged_command)
            cls.logger.error(f"Return code: {e.returncode}")
            raise
        except FileNotFoundError:
            if _mineru_python_unsupported():
                raise RuntimeError(f"mineru command not found. {_mineru_python_note()}")
            raise RuntimeError(
                "mineru command not found. Please ensure MinerU 3.x is properly installed:\n"
                f"{_MINERU_INSTALL_COMMAND} or uv {_MINERU_INSTALL_COMMAND}"
            )
        except Exception as e:
            error_message = redact_vlm_url(
                f"Unexpected error running mineru command: {e}"
            )
            cls.logger.error(error_message)
            raise RuntimeError(error_message) from e

    @classmethod
    def _find_mineru_output_files(
        cls, output_dir: Path, file_stem: str, method: str
    ) -> Tuple[Path, Path, Optional[Path], Path, bool]:
        """Locate MinerU outputs, preferring the structured v2 content list."""
        output_dir = Path(output_dir)
        file_stem_subdir = output_dir / file_stem

        search_dirs = [output_dir]
        if file_stem_subdir.is_dir():
            method_dir = file_stem_subdir / method
            nested_dirs = sorted(
                (path for path in file_stem_subdir.iterdir() if path.is_dir()),
                key=lambda path: path.name,
            )
            # Prefer the requested backend directory, then inspect any actual
            # directory emitted by newer MinerU backends.
            search_dirs.extend(
                path
                for path in [method_dir, file_stem_subdir, *nested_dirs]
                if path not in search_dirs
            )

        # Keep all candidates instead of resolving each filename independently.
        # MinerU bundles can contain the exact legacy file and a generic v2 file
        # side by side, in which case v2 must win. Conversely, a generic file in
        # a shared output root must not shadow an exact artifact in the
        # document-scoped `<output>/<stem>/...` tree.
        candidate_specs = (
            ("v2", True, f"{file_stem}_content_list_v2.json"),
            ("v2", False, "content_list_v2.json"),
            ("legacy", True, f"{file_stem}_content_list.json"),
            ("legacy", False, "content_list.json"),
        )
        candidates = []
        seen_paths = set()
        for directory_index, directory in enumerate(search_dirs):
            for content_version, is_exact, filename in candidate_specs:
                candidate = directory / filename
                if not candidate.is_file() or candidate in seen_paths:
                    continue
                seen_paths.add(candidate)
                is_document_scoped = (
                    file_stem_subdir.is_dir()
                    and candidate.parent.is_relative_to(file_stem_subdir)
                )
                candidates.append(
                    {
                        "path": candidate,
                        "version": content_version,
                        "is_exact": is_exact,
                        "is_document_scoped": is_document_scoped,
                        "directory_index": directory_index,
                    }
                )

        def candidate_key(
            candidate: Dict[str, Any],
        ) -> Tuple[int, int, int, int]:
            """Rank candidates by bundle scope, schema version, and specificity."""
            return (
                int(candidate["is_document_scoped"]),
                int(candidate["version"] == "v2"),
                int(candidate["is_exact"]),
                -candidate["directory_index"],
            )

        selected_candidate = max(candidates, key=candidate_key, default=None)
        v2_candidate = (
            selected_candidate
            if selected_candidate is not None and selected_candidate["version"] == "v2"
            else None
        )
        v2_file = v2_candidate["path"] if v2_candidate is not None else None

        legacy_candidates = [
            candidate for candidate in candidates if candidate["version"] == "legacy"
        ]
        if v2_candidate is not None:
            # A legacy companion in the same directory is the safest fallback
            # (and handles generic/exact pairs produced by one MinerU run).
            legacy_file_candidate = max(
                legacy_candidates,
                key=lambda candidate: (
                    int(candidate["path"].parent == v2_candidate["path"].parent),
                    *candidate_key(candidate),
                ),
                default=None,
            )
        else:
            legacy_file_candidate = selected_candidate
        legacy_file = (
            legacy_file_candidate["path"]
            if legacy_file_candidate is not None
            and legacy_file_candidate["version"] == "legacy"
            else None
        )

        selected_file = v2_file or legacy_file

        if selected_file is None:
            fallback_dir = (
                file_stem_subdir / method if file_stem_subdir.is_dir() else output_dir
            )
            selected_file = fallback_dir / f"{file_stem}_content_list.json"
            images_base_dir = fallback_dir
        else:
            images_base_dir = selected_file.parent

        markdown_file = selected_file.parent / f"{file_stem}.md"
        if not markdown_file.is_file():
            full_markdown_file = selected_file.parent / "full.md"
            if full_markdown_file.is_file():
                markdown_file = full_markdown_file

        return (
            markdown_file,
            selected_file,
            legacy_file if v2_file is not None else None,
            images_base_dir,
            v2_file is not None,
        )

    @classmethod
    def _read_output_files(
        cls,
        output_dir: Path,
        file_stem: str,
        method: str = "auto",
        include_layout_blocks: bool = False,
    ) -> Tuple[List[Dict[str, Any]], str]:
        """
        Read the output files generated by mineru

        Args:
            output_dir: Output directory
            file_stem: File name without extension
            method: Parsing method (used as fallback if subdirectory scan fails)
            include_layout_blocks: Keep v2 page headers, footers, page numbers,
                aside text, and page footnotes when true.

        Returns:
            Tuple containing (content list JSON, Markdown text)
        """
        (
            md_file,
            json_file,
            legacy_json_file,
            images_base_dir,
            is_v2,
        ) = cls._find_mineru_output_files(output_dir, file_stem, method)

        if is_v2:
            cls.logger.info(f"Using MinerU structured content list: {json_file}")
        elif not json_file.is_file():
            cls.logger.debug(
                f"No MinerU content list found, checked output directory: {json_file}"
            )

        def read_markdown(path: Path) -> str:
            if not path.is_file():
                return ""
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    return f.read()
            except (OSError, UnicodeDecodeError) as e:
                cls.logger.warning(f"Could not read markdown file {path}: {e}")
                return ""

        # Read markdown content. If v2 later falls back to a legacy file in a
        # different directory, this value is refreshed alongside the content list.
        md_content = read_markdown(md_file)

        # Read JSON content list. A malformed or empty v2 file should not make
        # otherwise usable legacy MinerU output unreadable.
        content_list: List[Dict[str, Any]] = []
        content_file_used = json_file
        if json_file.is_file():
            try:

                def load_json(path: Path) -> Any:
                    with open(path, "r", encoding="utf-8-sig") as f:
                        return json.load(f)

                try:
                    raw_content = load_json(json_file)
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                    if (
                        not is_v2
                        or legacy_json_file is None
                        or not legacy_json_file.is_file()
                    ):
                        raise
                    cls.logger.warning(
                        f"Could not read MinerU v2 content list {json_file}: {error}"
                    )
                    raw_content = load_json(legacy_json_file)
                    content_file_used = legacy_json_file
                    images_base_dir = legacy_json_file.parent
                    is_v2 = False
                    fallback_md = legacy_json_file.parent / f"{file_stem}.md"
                    if not fallback_md.is_file():
                        fallback_md = legacy_json_file.parent / "full.md"
                    if fallback_md.is_file():
                        md_file = fallback_md
                        md_content = read_markdown(md_file)
                    cls.logger.info(
                        f"Falling back to legacy MinerU content list: {legacy_json_file}"
                    )

                if is_v2:
                    try:
                        content_list = convert_mineru_content_list_v2(
                            raw_content,
                            include_layout_blocks=include_layout_blocks,
                        )
                    except MineruContentListV2Error as error:
                        cls.logger.warning(
                            f"Could not parse MinerU v2 content list {json_file}: {error}"
                        )
                        content_list = []

                    # A valid v2 file containing only filtered layout blocks is
                    # not useful to ingestion either, so use legacy output when
                    # it is available.
                    if (
                        not content_list
                        and legacy_json_file is not None
                        and legacy_json_file.is_file()
                    ):
                        raw_content = load_json(legacy_json_file)
                        content_list = raw_content
                        content_file_used = legacy_json_file
                        images_base_dir = legacy_json_file.parent
                        fallback_md = legacy_json_file.parent / f"{file_stem}.md"
                        if not fallback_md.is_file():
                            fallback_md = legacy_json_file.parent / "full.md"
                        if fallback_md.is_file():
                            md_file = fallback_md
                            md_content = read_markdown(md_file)
                        cls.logger.info(
                            f"Falling back to legacy MinerU content list: {legacy_json_file}"
                        )
                else:
                    content_list = raw_content

                if not isinstance(content_list, list):
                    cls.logger.warning(
                        f"Could not read JSON file {content_file_used}: "
                        "MinerU content list must be a JSON array"
                    )
                    return [], md_content

                # Normalize MinerU field aliases to the names expected by the
                # existing modal processors.
                field_aliases = {
                    "img_caption": "image_caption",
                    "img_footnote": "image_footnote",
                }
                for item in content_list:
                    if isinstance(item, dict):
                        for old_name, new_name in field_aliases.items():
                            if old_name in item and new_name not in item:
                                item[new_name] = item[old_name]
                            elif new_name in item and old_name not in item:
                                item[old_name] = item[new_name]

                # Always fix relative paths in content_list to absolute paths.
                cls.logger.info(
                    f"Fixing image paths in {content_file_used} with base directory: {images_base_dir}"
                )
                for item in content_list:
                    if isinstance(item, dict):
                        for field_name in [
                            "img_path",
                            "table_img_path",
                            "equation_img_path",
                        ]:
                            if field_name in item and item[field_name]:
                                img_path = item[field_name]
                                absolute_img_path = (
                                    images_base_dir / img_path
                                ).resolve()

                                # Security check: ensure the image path is within the base directory.
                                resolved_base = images_base_dir.resolve()
                                if not absolute_img_path.is_relative_to(resolved_base):
                                    cls.logger.warning(
                                        f"Potential path traversal detected in {field_name}: {img_path}. Skipping."
                                    )
                                    item[field_name] = ""
                                    continue

                                item[field_name] = str(absolute_img_path)

                        attach_public_media_urls(item)

            except Exception as e:
                cls.logger.warning(f"Could not read JSON file {json_file}: {e}")

        return content_list, md_content

    def parse_pdf(
        self,
        pdf_path: Union[str, Path],
        output_dir: Optional[str] = None,
        method: str = "auto",
        lang: Optional[str] = None,
        include_layout_blocks: bool = False,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse PDF document using MinerU 2.0

        Args:
            pdf_path: Path to the PDF file
            output_dir: Output directory path
            method: Parsing method (auto, txt, ocr)
            lang: Document language for OCR optimization
            include_layout_blocks: Keep MinerU v2 page-level layout blocks
                such as headers and page numbers.
            **kwargs: Additional parameters for mineru command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        try:
            # Convert to Path object for easier handling
            pdf_path = Path(pdf_path)
            if not pdf_path.exists():
                raise FileNotFoundError(f"PDF file does not exist: {pdf_path}")

            # Prepare output directory — use unique subdirectory to prevent
            # same-name file collisions when output_dir is shared (#51)
            if output_dir:
                base_output_dir = self._unique_output_dir(output_dir, pdf_path)
            else:
                base_output_dir = pdf_path.parent / "mineru_output"

            base_output_dir.mkdir(parents=True, exist_ok=True)

            mineru_input_path, mineru_output_dir, file_stem, temp_dir = (
                self._prepare_mineru_paths(pdf_path, base_output_dir)
            )

            try:
                # Run mineru command
                self._run_mineru_command(
                    input_path=mineru_input_path,
                    output_dir=mineru_output_dir,
                    method=method,
                    lang=lang,
                    **kwargs,
                )

                self._copy_mineru_output_tree(mineru_output_dir, base_output_dir)

                # Read the generated output files
                # Map backend to expected output directory name for better compatibility
                # MinerU 2.7.0+ uses different directory names based on backend:
                # - pipeline -> auto/
                # - vlm-* -> vlm/
                # - hybrid-* -> hybrid_auto/
                # Note: _read_output_files() will scan subdirectories automatically,
                # so this mapping is just for optimization and fallback
                # Use `or ""` to handle both missing keys and explicit None values
                backend = kwargs.get("backend") or ""
                if backend.startswith("vlm-"):
                    method = "vlm"
                elif backend.startswith("hybrid-"):
                    method = "hybrid_auto"

                content_list, _ = self._read_output_files(
                    base_output_dir,
                    file_stem,
                    method=method,
                    include_layout_blocks=include_layout_blocks,
                )
                return content_list
            finally:
                self._cleanup_mineru_temp_dir(temp_dir)

        except MineruExecutionError:
            raise
        except Exception as e:
            self.logger.error(f"Error in parse_pdf: {str(e)}")
            raise

    def parse_image(
        self,
        image_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        include_layout_blocks: bool = False,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse image document using MinerU 2.0

        Note: MinerU 2.0 natively supports .png, .jpeg, .jpg formats.
        Other formats (.bmp, .tiff, .tif, etc.) will be automatically converted to .png,
        or to one PDF for a TIFF with several pages.

        Args:
            image_path: Path to the image file
            output_dir: Output directory path
            lang: Document language for OCR optimization
            include_layout_blocks: Keep MinerU v2 page-level layout blocks
                such as headers and page numbers.
            **kwargs: Additional parameters for mineru command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        try:
            # Convert to Path object for easier handling
            image_path = Path(image_path)
            if not image_path.exists():
                raise FileNotFoundError(f"Image file does not exist: {image_path}")

            # Supported image formats by MinerU 2.0
            mineru_supported_formats = {".png", ".jpeg", ".jpg"}

            # All supported image formats (including those we can convert)
            all_supported_formats = {
                ".png",
                ".jpeg",
                ".jpg",
                ".bmp",
                ".tiff",
                ".tif",
                ".gif",
                ".webp",
            }

            ext = image_path.suffix.lower()
            if ext not in all_supported_formats:
                raise ValueError(
                    f"Unsupported image format: {ext}. Supported formats: {', '.join(all_supported_formats)}"
                )

            # Determine the actual image file to process
            actual_image_path = image_path
            temp_converted_file = None

            # If format is not natively supported by MinerU, convert it
            if ext not in mineru_supported_formats:
                self.logger.info(f"Converting {ext} image for MinerU compatibility...")

                try:
                    from PIL import Image
                except ImportError:
                    raise RuntimeError(
                        "PIL/Pillow is required for image format conversion. "
                        "Please install it using: pip install Pillow"
                    )

                # Create temporary directory for conversion
                temp_dir = Path(tempfile.mkdtemp())
                temp_converted_file = temp_dir / f"{image_path.stem}_converted.png"

                try:
                    # Open and convert image
                    with Image.open(image_path) as img:
                        pages = self._tiff_page_frames(img)
                        if len(pages) > 1:
                            # MinerU reads only the first frame of an image.
                            temp_converted_file = temp_converted_file.with_suffix(
                                ".pdf"
                            )
                            self._write_tiff_pages_to_pdf(
                                img, pages, temp_converted_file
                            )
                        else:
                            if img.format == "TIFF":
                                self._seek_tiff_page(img, pages[0])
                            img = self._prepare_image_for_mineru(img)

                            # Save as PNG
                            img.save(temp_converted_file, "PNG", optimize=True)
                        self.logger.info(
                            f"Successfully converted {image_path.name} to {temp_converted_file.suffix[1:].upper()} "
                            f"({len(pages)} page(s), {temp_converted_file.stat().st_size / 1024:.1f} KB)"
                        )

                        actual_image_path = temp_converted_file

                except Exception as e:
                    if temp_converted_file and temp_converted_file.exists():
                        temp_converted_file.unlink()
                    raise RuntimeError(
                        f"Failed to convert image {image_path.name}: {str(e)}"
                    )

            # Prepare output directory — use unique subdirectory to prevent
            # same-name file collisions when output_dir is shared (#51)
            if output_dir:
                base_output_dir = self._unique_output_dir(output_dir, image_path)
            else:
                base_output_dir = image_path.parent / "mineru_output"

            base_output_dir.mkdir(parents=True, exist_ok=True)

            mineru_input_path, mineru_output_dir, file_stem, mineru_temp_dir = (
                self._prepare_mineru_paths(
                    actual_image_path, base_output_dir, hash_path=image_path
                )
            )

            try:
                # Run mineru command (images are processed with OCR method)
                self._run_mineru_command(
                    input_path=mineru_input_path,
                    output_dir=mineru_output_dir,
                    method="ocr",  # Images require OCR method
                    lang=lang,
                    **kwargs,
                )

                self._copy_mineru_output_tree(mineru_output_dir, base_output_dir)

                # Read the generated output files
                content_list, _ = self._read_output_files(
                    base_output_dir,
                    file_stem,
                    method="ocr",
                    include_layout_blocks=include_layout_blocks,
                )
                return content_list

            except MineruExecutionError:
                raise

            finally:
                self._cleanup_mineru_temp_dir(mineru_temp_dir)

                # Clean up temporary converted file if it was created
                if temp_converted_file and temp_converted_file.exists():
                    try:
                        temp_converted_file.unlink()
                        temp_converted_file.parent.rmdir()  # Remove temp directory if empty
                    except Exception:
                        pass  # Ignore cleanup errors

        except Exception as e:
            self.logger.error(f"Error in parse_image: {str(e)}")
            raise

    def parse_office_doc(
        self,
        doc_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        method: str = "auto",
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse office document by first converting to PDF, then parsing with MinerU 2.0

        Note: This method requires LibreOffice to be installed separately for PDF conversion.
        MinerU 2.0 no longer includes built-in Office document conversion.

        Supported formats: .doc, .docx, .ppt, .pptx, .xls, .xlsx

        Args:
            doc_path: Path to the document file (.doc, .docx, .ppt, .pptx, .xls, .xlsx)
            output_dir: Output directory path
            lang: Document language for OCR optimization
            method: Parsing method for the converted PDF (auto, txt, ocr)
            **kwargs: Additional parameters for mineru command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        try:
            # Convert Office document to PDF using base class method
            pdf_path = self.convert_office_to_pdf(doc_path, output_dir)

            # Parse the converted PDF
            return self.parse_pdf(
                pdf_path=pdf_path,
                output_dir=output_dir,
                method=method,
                lang=lang,
                **kwargs,
            )

        except Exception as e:
            self.logger.error(f"Error in parse_office_doc: {str(e)}")
            raise

    def parse_document(
        self,
        file_path: Union[str, Path],
        method: str = "auto",
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse document using MinerU 2.0 based on file extension

        Args:
            file_path: Path to the file to be parsed
            method: Parsing method (auto, txt, ocr)
            output_dir: Output directory path
            lang: Document language for OCR optimization
            **kwargs: Additional parameters for mineru command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        # Convert to Path object
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(f"File does not exist: {file_path}")

        # Get file extension
        ext = file_path.suffix.lower()

        # Choose appropriate parser based on file type
        if ext == ".pdf":
            return self.parse_pdf(file_path, output_dir, method, lang, **kwargs)
        elif ext in self.IMAGE_FORMATS:
            return self.parse_image(file_path, output_dir, lang, **kwargs)
        elif ext in self.OFFICE_FORMATS:
            self.logger.warning(
                f"Warning: Office document detected ({ext}). "
                f"MinerU 2.0 requires conversion to PDF first."
            )
            return self.parse_office_doc(
                file_path, output_dir, lang, method=method, **kwargs
            )
        elif ext in self.TEXT_FORMATS:
            return self.parse_text_file(file_path, output_dir, lang, **kwargs)
        elif ext in HTML_FILE_EXTENSIONS:
            raise html_requires_docling_error(file_path)
        else:
            # For unsupported file types, try as PDF
            self.logger.warning(
                f"Warning: Unsupported file extension '{ext}', "
                f"attempting to parse as PDF"
            )
            return self.parse_pdf(file_path, output_dir, method, lang, **kwargs)

    def check_installation(self) -> bool:
        """
        Check if a supported MinerU (3.x) is properly installed

        Runs ``mineru --version``. MinerU 4.0 and later are rejected because
        4.0 replaced the command line this parser drives. The reason is kept
        in ``installation_error`` (and logged at debug level), as is MinerU's
        last line of output when the command exits non-zero, and the Python
        limit when ``mineru`` is missing on a Python no MinerU 3.x release
        supports (3.14 or later). Output that does not state a recognisable
        MinerU version is accepted, as long as the command succeeds.

        Returns:
            bool: True if installation is valid, False otherwise
        """
        self.installation_error = None
        try:
            # Prepare subprocess parameters to hide console window on Windows
            subprocess_kwargs = {
                "capture_output": True,
                "text": True,
                "check": True,
                "encoding": "utf-8",
                "errors": "ignore",
            }

            # Hide console window on Windows
            if _IS_WINDOWS:
                subprocess_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            result = subprocess.run(["mineru", "--version"], **subprocess_kwargs)
        except FileNotFoundError:
            if _mineru_python_unsupported():
                self.installation_error = (
                    f"The `mineru` command was not found. {_mineru_python_note()}"
                )
            self.logger.debug(
                "MinerU is not properly installed. "
                f"Please install it using: {_MINERU_INSTALL_COMMAND}"
            )
            return False
        except subprocess.CalledProcessError as e:
            # `mineru` exists but cannot start (e.g. an ImportError for a
            # missing system library): say why rather than suggesting pip.
            self.installation_error = _describe_mineru_version_failure(e)
            self.logger.debug(self.installation_error)
            return False

        version_output = "\n".join(
            stream.strip()
            for stream in (result.stdout, getattr(result, "stderr", None))
            if stream and stream.strip()
        )
        self.logger.debug(f"MinerU version: {version_output}")
        version = _parse_mineru_version(version_output)
        if version is not None and version[1] >= _MINERU_FIRST_UNSUPPORTED_MAJOR:
            self.installation_error = _describe_unsupported_mineru(version[0])
            # Debug only: the callers that act on the result (RAGAnything,
            # BatchParser, the --check CLI) report installation_error once.
            self.logger.debug(self.installation_error)
            return False
        return True


class DoclingParser(Parser):
    """
    Docling document parsing utility class.

    Specialized in parsing Office documents and HTML files, converting the content
    into structured data and generating markdown and JSON output.

    Backed by the Docling Python API (`docling.document_converter.DocumentConverter`)
    to avoid subprocess overhead and re-initialization of Docling's deep-learning
    models on every call. A `DocumentConverter` instance is built lazily on first
    use and cached per pipeline-option combination so that subsequent parses
    against the same configuration reuse already-loaded models.

    Compatibility changes vs. earlier CLI-subprocess implementation
    ----------------------------------------------------------------
    - `check_installation()` now returns True iff the Docling Python package
      can be imported (`docling.document_converter.DocumentConverter`). The
      previous behavior of probing the `docling` CLI executable on PATH is
      gone; environments that ship the CLI without the importable package
      (or vice versa) will see a different result than before.
    - The legacy `env={...}` kwarg is still accepted for source-level
      compatibility but is **ignored**: the Python API does not run a
      subprocess, so per-call environment overrides no longer take effect.
      Callers needing model-cache, proxy, or CUDA configuration should set
      the corresponding environment variables in the parent process before
      instantiating `DoclingParser`, or configure Docling directly via
      `_get_converter` kwargs (`artifacts_path`, `table_mode`, ...).
    - JSON and Markdown artifacts are still written to
      `<output_dir>/<file_stem>/docling/` for backward compatibility, but
      they are produced by Docling's `export_to_dict()` /
      `export_to_markdown()` rather than by the CLI's serializer; expect the
      same logical content but not byte-identical files (key ordering,
      whitespace, optional fields may differ).

    Concurrency
    -----------
    The internal converter cache is guarded by a lock so that a single
    `DoclingParser` instance can be safely shared across threads without
    duplicating Docling model loads on first use.
    """

    # Define Docling-specific formats
    HTML_FORMATS = set(HTML_FILE_EXTENSIONS)

    def __init__(self) -> None:
        """Initialize DoclingParser"""
        super().__init__()
        # Cache of DocumentConverter instances keyed by pipeline-option tuple,
        # so that loaded layout/OCR/table models are reused across calls.
        # The lock guards concurrent first-use from creating duplicate
        # converters (and re-loading models) when the same DoclingParser
        # instance is shared across threads.
        self._converter_cache: Dict[Tuple, Any] = {}
        self._converter_cache_lock = threading.Lock()

    def parse_pdf(
        self,
        pdf_path: Union[str, Path],
        output_dir: Optional[str] = None,
        method: str = "auto",
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse PDF document using Docling

        Args:
            pdf_path: Path to the PDF file
            output_dir: Output directory path
            method: Parsing method (auto, txt, ocr)
            lang: Document language for OCR optimization
            **kwargs: Additional parameters for docling command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        try:
            # Convert to Path object for easier handling
            pdf_path = Path(pdf_path)
            if not pdf_path.exists():
                raise FileNotFoundError(f"PDF file does not exist: {pdf_path}")

            name_without_suff = pdf_path.stem

            # Prepare output directory — use unique subdirectory to prevent
            # same-name file collisions when output_dir is shared (#51)
            if output_dir:
                base_output_dir = self._unique_output_dir(output_dir, pdf_path)
            else:
                base_output_dir = pdf_path.parent / "docling_output"

            base_output_dir.mkdir(parents=True, exist_ok=True)

            # Parse via the Docling Python API and convert directly from the
            # in-memory dict, bypassing the JSON disk round-trip.
            doc_dict = self._run_docling_python(
                input_path=pdf_path,
                output_dir=base_output_dir,
                file_stem=name_without_suff,
                **kwargs,
            )
            file_subdir = base_output_dir / name_without_suff / "docling"
            content_list = self.read_from_block_recursive(
                doc_dict["body"], "body", file_subdir, 0, "0", doc_dict
            )
            return content_list

        except Exception as e:
            self.logger.error(f"Error in parse_pdf: {str(e)}")
            raise

    def parse_document(
        self,
        file_path: Union[str, Path],
        method: str = "auto",
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse document using Docling based on file extension

        Args:
            file_path: Path to the file to be parsed or URL
            method: Parsing method
            output_dir: Output directory path
            lang: Document language for optimization
            **kwargs: Additional parameters for docling command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        downloaded_temp_file = None

        try:
            # Check if input is a URL
            if self._is_url(file_path):
                file_path = self._download_file(file_path)
                downloaded_temp_file = file_path

            # Convert to Path object
            file_path = Path(file_path)
            if not file_path.exists():
                raise FileNotFoundError(f"File does not exist: {file_path}")

            # Get file extension
            ext = file_path.suffix.lower()

            # Choose appropriate parser based on file type
            if ext == ".pdf":
                return self.parse_pdf(file_path, output_dir, method, lang, **kwargs)
            elif ext in self.OFFICE_FORMATS:
                return self.parse_office_doc(file_path, output_dir, lang, **kwargs)
            elif ext in self.HTML_FORMATS:
                return self.parse_html(file_path, output_dir, lang, **kwargs)
            elif ext in self.TEXT_FORMATS:
                # Already text: read directly, as the other parsers do
                return self.parse_text_file(file_path, output_dir, lang, **kwargs)
            else:
                raise ValueError(
                    f"Unsupported file format: {ext}. "
                    f"Docling only supports PDF files, Office formats ({', '.join(self.OFFICE_FORMATS)}), "
                    f"HTML formats ({', '.join(self.HTML_FORMATS)}) "
                    f"and text formats ({', '.join(self.TEXT_FORMATS)})"
                )
        finally:
            # Clean up temporary file if we downloaded one
            if downloaded_temp_file and downloaded_temp_file.exists():
                try:
                    downloaded_temp_file.unlink()
                    self.logger.debug(f"Removed temporary file: {downloaded_temp_file}")
                except Exception as e:
                    self.logger.warning(
                        f"Failed to remove temporary file {downloaded_temp_file}: {e}"
                    )

    def _get_converter(self, **kwargs) -> Any:
        """
        Lazily build and cache a `DocumentConverter` configured from kwargs.

        Caches one converter per distinct pipeline-option tuple so that Docling's
        layout, OCR, and TableFormer models are loaded only once per process for
        a given configuration, drastically reducing per-document latency on
        multi-document workloads.

        Recognized kwargs (all optional):
            table_mode (str): "fast" (default) or "accurate" – TableFormer mode.
            tables (bool): Enable table structure recognition (default: True).
            allow_ocr (bool): Enable OCR on scanned content (default: True).
            artifacts_path (str): Path to a custom Docling models directory.
        """
        from docling.document_converter import DocumentConverter, PdfFormatOption
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            PdfPipelineOptions,
            TableFormerMode,
        )

        table_mode = str(kwargs.get("table_mode", "fast")).lower()
        do_tables = bool(kwargs.get("tables", True))
        do_ocr = bool(kwargs.get("allow_ocr", True))
        artifacts_path = kwargs.get("artifacts_path")

        cache_key = (table_mode, do_tables, do_ocr, artifacts_path)
        # Fast path: snapshot read outside the lock (dict reads are atomic in
        # CPython for hashable keys) so the common cache-hit case stays
        # contention-free.
        cached = self._converter_cache.get(cache_key)
        if cached is not None:
            return cached

        pipeline_options = PdfPipelineOptions()
        if hasattr(pipeline_options, "do_ocr"):
            pipeline_options.do_ocr = do_ocr
        if hasattr(pipeline_options, "do_table_structure"):
            pipeline_options.do_table_structure = do_tables
        if hasattr(pipeline_options, "table_structure_options"):
            try:
                pipeline_options.table_structure_options.mode = (
                    TableFormerMode.ACCURATE
                    if table_mode == "accurate"
                    else TableFormerMode.FAST
                )
            except Exception as e:  # pragma: no cover - defensive
                self.logger.debug(f"Could not set TableFormer mode '{table_mode}': {e}")
        if artifacts_path and hasattr(pipeline_options, "artifacts_path"):
            pipeline_options.artifacts_path = artifacts_path

        # Ask Docling to embed picture bytes in the exported dict so that
        # `read_from_block` can extract them from `block["image"]["uri"]`
        # without a second pass over the source document.
        if hasattr(pipeline_options, "generate_picture_images"):
            pipeline_options.generate_picture_images = True
        if hasattr(pipeline_options, "images_scale"):
            pipeline_options.images_scale = 2.0

        # Slow path: serialize converter construction so that concurrent
        # first-use against the same cache_key doesn't load Docling's models
        # twice. We re-check the cache under the lock to avoid a double build
        # when two threads race past the fast-path check above.
        with self._converter_cache_lock:
            cached = self._converter_cache.get(cache_key)
            if cached is not None:
                return cached
            converter = DocumentConverter(
                format_options={
                    InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
                }
            )
            self._converter_cache[cache_key] = converter
            return converter

    def _run_docling_python(
        self,
        input_path: Union[str, Path],
        output_dir: Union[str, Path],
        file_stem: str,
        **kwargs,
    ) -> Dict[str, Any]:
        """
        Parse `input_path` through the Docling Python API and return the
        exported document dict.

        Replaces the legacy `_run_docling_command` path that shelled out to the
        `docling` CLI. JSON and Markdown artifacts are still written to
        `<output_dir>/<file_stem>/docling/` for backward compatibility, but the
        document dict is also fed directly to `read_from_block_recursive`
        without an intermediate disk round-trip.

        Args:
            input_path: Source document.
            output_dir: Base output directory (a `<file_stem>/docling`
                subdirectory will be created inside it).
            file_stem: File name without extension, used for the subdirectory
                and the output artifact filenames.
            **kwargs: Forwarded to `_get_converter`. The legacy `env` kwarg is
                still accepted for backward compatibility but has no effect
                under the Python API.

        Returns:
            The Docling document exported via `export_to_dict()`.
        """
        file_output_dir = Path(output_dir) / file_stem / "docling"
        file_output_dir.mkdir(parents=True, exist_ok=True)

        # The legacy CLI path accepted an `env` mapping. Validate it for type
        # compatibility but otherwise drop it: the Python API does not need
        # subprocess environment overrides.
        custom_env = kwargs.pop("env", None)
        if custom_env is not None:
            if not isinstance(custom_env, dict):
                raise TypeError(
                    f"env must be a dictionary, got {type(custom_env).__name__}"
                )
            for k, v in custom_env.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    raise TypeError("env keys and values must be strings")
            self.logger.debug(
                "DoclingParser: 'env' kwarg accepted for backward compatibility "
                "but ignored by the Python API path."
            )

        try:
            converter = self._get_converter(**kwargs)
        except ImportError as e:
            raise RuntimeError(
                "Docling Python API is not available. Install it with: "
                "pip install docling"
            ) from e

        try:
            result = converter.convert(str(input_path))
        except Exception as e:
            self.logger.error(f"Error running Docling Python API on {input_path}: {e}")
            raise

        doc = result.document
        try:
            doc_dict = doc.export_to_dict()
        except Exception as e:
            self.logger.error(f"Failed to export Docling document to dict: {e}")
            raise

        # Persist JSON + Markdown artifacts on disk to preserve the file layout
        # produced by the previous CLI-based implementation. Failures here are
        # logged but do not abort parsing, since callers only require the
        # in-memory dict.
        json_path = file_output_dir / f"{file_stem}.json"
        try:
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(doc_dict, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.logger.warning(f"Could not write Docling JSON to {json_path}: {e}")

        md_path = file_output_dir / f"{file_stem}.md"
        try:
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(doc.export_to_markdown())
        except Exception as e:
            self.logger.warning(f"Could not write Docling Markdown to {md_path}: {e}")

        self.logger.info(
            f"Docling Python API parse completed for {Path(input_path).name}"
        )
        return doc_dict

    def read_from_block_recursive(
        self,
        block,
        type: str,
        output_dir: Path,
        cnt: int,
        num: str,
        docling_content: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        content_list = []
        if not block.get("children"):
            # body and groups only hold children; an empty one (e.g. the body
            # of an empty document) has no content of its own to convert.
            if type not in ["groups", "body"]:
                cnt += 1
                content_list.append(
                    self.read_from_block(
                        block, type, output_dir, cnt, num, docling_content
                    )
                )
        else:
            if type not in ["groups", "body"]:
                cnt += 1
                content_list.append(
                    self.read_from_block(
                        block, type, output_dir, cnt, num, docling_content
                    )
                )
            members = block["children"]
            is_inline = type == "groups" and block.get("label") == "inline"
            inline_runs = []
            for member in members:
                cnt += 1
                member_tag = member["$ref"]
                # JSON References follow the form "#/<type>/<index>" (e.g. "#/body/0")
                ref_parts = member_tag.split("/")
                if len(ref_parts) < 3:
                    self.logger.warning(
                        f"Unexpected $ref format (expected #/<type>/<index>): {member_tag!r}"
                    )
                    continue
                member_type = ref_parts[1]
                member_num = ref_parts[2]
                try:
                    member_block = docling_content[member_type][int(member_num)]
                except (KeyError, ValueError, IndexError) as e:
                    self.logger.warning(f"Could not resolve $ref {member_tag!r}: {e}")
                    continue
                if (
                    is_inline
                    and member_type == "texts"
                    and member_block.get("label") == "text"
                    and not member_block.get("children")
                ):
                    # Docling keeps spaces in the runs, sometimes in a run of
                    # their own that read_from_block skips as empty.
                    inline_runs.append(member_block["orig"])
                content_list.extend(
                    self.read_from_block_recursive(
                        member_block,
                        member_type,
                        output_dir,
                        cnt,
                        member_num,
                        docling_content,
                    )
                )
            # Formatting changes inside a paragraph are not paragraph breaks.
            # Keep mixed groups (e.g. equations) and page boundaries intact.
            if (
                len(inline_runs) == len(members)
                and content_list
                and len({item["page_idx"] for item in content_list}) == 1
            ):
                return [{**content_list[0], "text": "".join(inline_runs)}]
        # read_from_block returns None for items without content
        return [item for item in content_list if item is not None]

    @staticmethod
    def _ref_texts(refs, docling_content: Optional[Dict[str, Any]]) -> List[str]:
        """Texts of the items Docling links by reference, e.g. a picture's captions."""
        texts = []
        for ref in refs or []:
            # References follow the form {"$ref": "#/texts/<index>"}
            try:
                _, ref_type, ref_num = ref["$ref"].split("/")
                text = docling_content[ref_type][int(ref_num)]["orig"]
            except (AttributeError, TypeError, KeyError, ValueError, IndexError):
                continue
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())
        return texts

    @staticmethod
    def _docling_heading_level(block: Dict[str, Any]) -> Optional[int]:
        """MinerU-style ``text_level`` for a Docling title or section header.

        The document title is level 1. Docling numbers section headers from 1
        below it, so a section header of level ``n`` becomes ``n + 1``.
        """
        label = block.get("label")
        if label == "title":
            return 1
        if label != "section_header":
            return None
        level = block.get("level")
        if type(level) is not int or level < 1:
            level = 1
        return level + 1

    def read_from_block(
        self,
        block,
        type: str,
        output_dir: Path,
        cnt: int,
        num: str,
        docling_content: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        # Docling provenance uses one-based source pages. Block counts are
        # unrelated to pagination, including for nested groups or long pages.
        # A multi-page item is anchored to its first source page; unpaginated
        # formats retain the content-list convention of page_idx=0.
        page_idx = 0
        for provenance in block.get("prov") or []:
            page_no = provenance.get("page_no")
            if isinstance(page_no, int) and page_no > 0:
                page_idx = page_no - 1
                break

        if type == "texts":
            # Docling also emits empty text items (e.g. an HTML page's empty
            # <title>); they carry no content.
            if not block["orig"].strip():
                return None
            if block["label"] == "formula":
                return {
                    "type": "equation",
                    "img_path": "",
                    "text": block["orig"],
                    "text_format": "unknown",
                    "page_idx": page_idx,
                }
            else:
                item = {
                    "type": "text",
                    "text": block["orig"],
                    "page_idx": page_idx,
                }
                # Headings keep their level like MinerU's ``text_level``, so
                # section paths and heading-aware context work for Docling.
                text_level = self._docling_heading_level(block)
                if text_level is not None:
                    item["text_level"] = text_level
                return item
        elif type == "pictures":
            base64_uri = (block.get("image") or {}).get("uri")
            if not base64_uri:
                # Nothing to describe, e.g. every <img> of an HTML page (Docling
                # does not fetch them). Docling emits the caption (or the alt
                # text when there is no caption) as a separate text item, so a
                # placeholder would only add noise to the index.
                self.logger.debug(f"Skipping picture {num} without image data")
                return None
            try:
                # base64 data URIs have the form "data:<mime>;base64,<data>"
                # but some exporters may omit the prefix
                parts = base64_uri.split(",", 1)
                base64_str = parts[1] if len(parts) == 2 else parts[0]
                # Create images directory within the docling subdirectory
                image_dir = output_dir / "images"
                image_dir.mkdir(parents=True, exist_ok=True)  # Ensure directory exists
                image_path = image_dir / f"image_{num}.png"
                with open(image_path, "wb") as f:
                    f.write(base64.b64decode(base64_str))
                return {
                    "type": "image",
                    "img_path": str(image_path.resolve()),  # Convert to absolute path
                    "image_caption": self._ref_texts(
                        block.get("captions"), docling_content
                    ),
                    "image_footnote": self._ref_texts(
                        block.get("footnotes"), docling_content
                    ),
                    "page_idx": page_idx,
                }
            except Exception as e:
                self.logger.warning(f"Failed to process image {num}: {e}")
                return None
        elif type == "tables":
            # Docling links a table's captions and footnotes by reference, as
            # for pictures; it sets no caption or footnote key.
            return {
                "type": "table",
                "img_path": "",
                "table_caption": self._ref_texts(
                    block.get("captions"), docling_content
                ),
                "table_footnote": self._ref_texts(
                    block.get("footnotes"), docling_content
                ),
                "table_body": block.get("data", []),
                "page_idx": page_idx,
            }
        else:
            # Key-value, form and field items. Without a table body this whole
            # entry is hashed into the document ID, so changing it would change
            # the IDs of documents that were already ingested.
            try:
                return {
                    "type": "table",
                    "img_path": "",
                    "table_caption": block.get("caption", ""),
                    "table_footnote": block.get("footnote", ""),
                    "table_body": block.get("data", []),
                    "page_idx": page_idx,
                }
            except Exception as e:
                self.logger.warning(f"Failed to process table {num}: {e}")
                return {
                    "type": "text",
                    "text": f"[Table processing failed: {block.get('caption', '')}]",
                    "page_idx": page_idx,
                }

    def parse_office_doc(
        self,
        doc_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse office document directly using Docling

        Supported formats: .doc, .docx, .ppt, .pptx, .xls, .xlsx

        Args:
            doc_path: Path to the document file
            output_dir: Output directory path
            lang: Document language for optimization
            **kwargs: Additional parameters for docling command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        try:
            # Convert to Path object
            doc_path = Path(doc_path)
            if not doc_path.exists():
                raise FileNotFoundError(f"Document file does not exist: {doc_path}")

            if doc_path.suffix.lower() not in self.OFFICE_FORMATS:
                raise ValueError(f"Unsupported office format: {doc_path.suffix}")

            name_without_suff = doc_path.stem

            # Prepare output directory — use unique subdirectory to prevent
            # same-name file collisions when output_dir is shared (#51)
            if output_dir:
                base_output_dir = self._unique_output_dir(output_dir, doc_path)
            else:
                base_output_dir = doc_path.parent / "docling_output"

            base_output_dir.mkdir(parents=True, exist_ok=True)

            doc_dict = self._run_docling_python(
                input_path=doc_path,
                output_dir=base_output_dir,
                file_stem=name_without_suff,
                **kwargs,
            )
            file_subdir = base_output_dir / name_without_suff / "docling"
            content_list = self.read_from_block_recursive(
                doc_dict["body"], "body", file_subdir, 0, "0", doc_dict
            )
            return content_list

        except Exception as e:
            self.logger.error(f"Error in parse_office_doc: {str(e)}")
            raise

    def parse_html(
        self,
        html_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        """
        Parse HTML document using Docling

        Supported formats: .html, .htm, .xhtml

        Args:
            html_path: Path to the HTML file
            output_dir: Output directory path
            lang: Document language for optimization
            **kwargs: Additional parameters for docling command

        Returns:
            List[Dict[str, Any]]: List of content blocks
        """
        try:
            # Convert to Path object
            html_path = Path(html_path)
            if not html_path.exists():
                raise FileNotFoundError(f"HTML file does not exist: {html_path}")

            if html_path.suffix.lower() not in self.HTML_FORMATS:
                raise ValueError(f"Unsupported HTML format: {html_path.suffix}")

            name_without_suff = html_path.stem

            # Prepare output directory — use unique subdirectory to prevent
            # same-name file collisions when output_dir is shared (#51)
            if output_dir:
                base_output_dir = self._unique_output_dir(output_dir, html_path)
            else:
                base_output_dir = html_path.parent / "docling_output"

            base_output_dir.mkdir(parents=True, exist_ok=True)

            doc_dict = self._run_docling_python(
                input_path=html_path,
                output_dir=base_output_dir,
                file_stem=name_without_suff,
                **kwargs,
            )
            file_subdir = base_output_dir / name_without_suff / "docling"
            content_list = self.read_from_block_recursive(
                doc_dict["body"], "body", file_subdir, 0, "0", doc_dict
            )
            return content_list

        except Exception as e:
            self.logger.error(f"Error in parse_html: {str(e)}")
            raise

    def check_installation(self) -> bool:
        """
        Check whether the Docling Python package is importable.

        Returns:
            bool: True if `docling.document_converter.DocumentConverter` can be
                imported, False otherwise.

        Note:
            This is a behavior change from the previous CLI-subprocess
            implementation, which probed the `docling` executable on PATH.
            Some environments may have the CLI installed without the Python
            package (or vice versa) and will therefore see a different
            result. The Python-API path is what `parse_pdf`,
            `parse_office_doc`, and `parse_html` actually exercise, so this
            check is now a faithful pre-flight for those entry points.
        """
        try:
            from docling.document_converter import DocumentConverter  # noqa: F401

            return True
        except ImportError:
            self.logger.debug(
                "Docling Python package is not installed. "
                "Install it with: pip install docling"
            )
            return False


class PaddleOCRParser(Parser):
    """PaddleOCR document parser with optional PDF page rendering support."""

    def __init__(self, default_lang: str = "en") -> None:
        super().__init__()
        self.default_lang = default_lang
        self._ocr_instances: Dict[str, Any] = {}

    def _require_paddleocr(self):
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise ImportError(
                "PaddleOCR parser requires optional dependency `paddleocr`. "
                "Install with `pip install -e '.[paddleocr]'` or "
                "`uv sync --extra paddleocr`. "
                "PaddleOCR also needs `paddlepaddle`; install it from "
                "https://www.paddlepaddle.org.cn/install/quick."
            ) from exc
        return PaddleOCR

    def _get_ocr(self, lang: Optional[str] = None):
        PaddleOCR = self._require_paddleocr()
        language = (lang or self.default_lang).strip() or self.default_lang
        cached = self._ocr_instances.get(language)
        if cached is not None:
            return cached

        init_candidates = [
            {"lang": language, "show_log": False},
            {"lang": language},
            {},
        ]
        last_exception = None
        for candidate_kwargs in init_candidates:
            try:
                ocr = PaddleOCR(**candidate_kwargs)
                self._ocr_instances[language] = ocr
                return ocr
            except Exception as exc:  # pragma: no cover - defensive fallback
                last_exception = exc
                continue

        raise RuntimeError(
            f"Unable to initialize PaddleOCR for language '{language}': {last_exception}"
        )

    def _extract_text_lines(self, result: Any) -> List[str]:
        lines: List[str] = []

        def append_text(text: str) -> None:
            clean_text = text.strip()
            if clean_text:
                lines.append(clean_text)

        if isinstance(result, str):
            append_text(result)
            return lines

        def visit(node: Any) -> None:
            if node is None:
                return

            if hasattr(node, "to_dict"):
                try:
                    visit(node.to_dict())
                    return
                except Exception:
                    pass

            if isinstance(node, dict):
                rec_texts = node.get("rec_texts")
                if isinstance(rec_texts, list):
                    for item in rec_texts:
                        if isinstance(item, str):
                            append_text(item)
                        else:
                            visit(item)

                text_value = node.get("text")
                if isinstance(text_value, str):
                    append_text(text_value)

                texts_value = node.get("texts")
                if isinstance(texts_value, list):
                    for item in texts_value:
                        if isinstance(item, str):
                            append_text(item)
                        else:
                            visit(item)

                # A result's remaining fields describe the OCR operation, not
                # document text (e.g. input_path, limit_type, and text_type).
                # Empty recognized-text lists must also stop here so blank
                # pages do not acquire metadata as content.
                if (
                    isinstance(rec_texts, list)
                    or isinstance(text_value, str)
                    or isinstance(texts_value, list)
                ):
                    return

                # Avoid double-visiting keys we already handled above; this prevents
                # accidental duplication without content-level deduplication.
                for key, value in node.items():
                    if key in {"rec_texts", "text", "texts"}:
                        continue
                    visit(value)
                return

            if isinstance(node, (list, tuple)):
                if node and all(isinstance(item, str) for item in node):
                    for item in node:
                        append_text(item)
                    return

                if (
                    len(node) >= 2
                    and isinstance(node[1], (list, tuple))
                    and len(node[1]) >= 1
                    and isinstance(node[1][0], str)
                ):
                    append_text(node[1][0])
                    return

                if (
                    len(node) >= 1
                    and isinstance(node[0], str)
                    and (len(node) == 1 or isinstance(node[1], (int, float)))
                ):
                    append_text(node[0])
                    return

                for item in node:
                    visit(item)
                return

            if isinstance(node, str):
                append_text(node)
                return

        visit(result)
        return lines

    def _ocr_input(
        self, input_data: Any, lang: Optional[str] = None, cls_enabled: bool = True
    ) -> List[str]:
        ocr = self._get_ocr(lang=lang)

        if hasattr(ocr, "ocr"):
            try:
                result = ocr.ocr(input_data, cls=cls_enabled)
            except TypeError:
                result = ocr.ocr(input_data)
            return self._extract_text_lines(result)

        if hasattr(ocr, "predict"):
            result = ocr.predict(input_data)
            return self._extract_text_lines(result)

        raise RuntimeError(
            "Unsupported PaddleOCR API: expected `ocr` or `predict` method."
        )

    def _extract_pdf_page_inputs(self, pdf_path: Path) -> Iterator[Tuple[int, Any]]:
        try:
            import pypdfium2 as pdfium
        except ImportError as exc:
            raise ImportError(
                "PDF parsing with parser='paddleocr' requires `pypdfium2`. "
                "Install with `pip install -e '.[paddleocr]'` or "
                "`uv sync --extra paddleocr`."
            ) from exc

        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            total_pages = len(pdf)
            for page_idx in range(total_pages):
                page = pdf[page_idx]
                try:
                    rendered = page.render(scale=2.0)
                    if hasattr(rendered, "to_pil"):
                        yield (page_idx, rendered.to_pil())
                    elif hasattr(rendered, "to_numpy"):
                        yield (page_idx, rendered.to_numpy())
                    else:
                        raise RuntimeError(
                            "Unsupported rendered page format from pypdfium2."
                        )
                finally:
                    if hasattr(page, "close"):
                        page.close()
        finally:
            if hasattr(pdf, "close"):
                pdf.close()

    def _ocr_rendered_page(
        self, rendered_page: Any, lang: Optional[str] = None, cls_enabled: bool = True
    ) -> List[str]:
        if hasattr(rendered_page, "save"):
            temp_image_path: Optional[Path] = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as temp:
                    temp_image_path = Path(temp.name)
                rendered_page.save(temp_image_path)
                return self._ocr_input(
                    str(temp_image_path), lang=lang, cls_enabled=cls_enabled
                )
            finally:
                if temp_image_path is not None and temp_image_path.exists():
                    try:
                        temp_image_path.unlink()
                    except Exception:
                        pass

        return self._ocr_input(rendered_page, lang=lang, cls_enabled=cls_enabled)

    def parse_pdf(
        self,
        pdf_path: Union[str, Path],
        output_dir: Optional[str] = None,
        method: str = "auto",
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        del output_dir, method
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF file does not exist: {pdf_path}")

        cls_enabled = kwargs.get("cls", True)
        content_list: List[Dict[str, Any]] = []
        page_inputs = self._extract_pdf_page_inputs(pdf_path)
        try:
            for page_idx, rendered_page in page_inputs:
                page_lines = self._ocr_rendered_page(
                    rendered_page, lang=lang, cls_enabled=cls_enabled
                )
                for text in page_lines:
                    content_list.append(
                        {"type": "text", "text": text, "page_idx": int(page_idx)}
                    )
        finally:
            # Ensure we promptly release PDF handles even if OCR fails mid-stream.
            close = getattr(page_inputs, "close", None)
            if callable(close):
                close()
        return content_list

    def _parse_tiff_pages(
        self,
        image_path: Path,
        first_page_idx: int,
        lang: Optional[str] = None,
        cls_enabled: bool = True,
    ) -> Optional[List[Dict[str, Any]]]:
        """OCR a multi-page TIFF page by page, as for PDFs.

        PaddleOCR 2.x reads only the first frame, and 3.x returns the lines of
        all frames without their page numbers. Returns None for a single page
        or a file Pillow cannot open, which go to PaddleOCR directly.
        """
        from PIL import Image

        try:
            img = Image.open(image_path)
        except Exception as e:
            self.logger.debug(f"Pillow cannot open {image_path.name}: {e}")
            return None
        with img:
            pages = self._tiff_page_frames(img)
            if len(pages) == 1:
                return None
            content_list: List[Dict[str, Any]] = []
            for index, frame in enumerate(pages):
                self._load_tiff_page(img, frame, index + 1)
                for text in self._ocr_rendered_page(
                    img.convert("RGB"), lang=lang, cls_enabled=cls_enabled
                ):
                    content_list.append(
                        {
                            "type": "text",
                            "text": text,
                            "page_idx": first_page_idx + index,
                        }
                    )
            return content_list

    def parse_image(
        self,
        image_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        del output_dir
        image_path = Path(image_path)
        if not image_path.exists():
            raise FileNotFoundError(f"Image file does not exist: {image_path}")

        ext = image_path.suffix.lower()
        if ext not in self.IMAGE_FORMATS:
            raise ValueError(
                f"Unsupported image format: {ext}. Supported formats: {', '.join(sorted(self.IMAGE_FORMATS))}"
            )

        cls_enabled = kwargs.get("cls", True)
        page_idx = int(kwargs.get("page_idx", 0))
        if ext in (".tif", ".tiff"):
            content_list = self._parse_tiff_pages(
                image_path, page_idx, lang=lang, cls_enabled=cls_enabled
            )
            if content_list is not None:
                return content_list

        text_lines = self._ocr_input(
            str(image_path), lang=lang, cls_enabled=cls_enabled
        )
        return [
            {"type": "text", "text": text, "page_idx": page_idx} for text in text_lines
        ]

    def parse_office_doc(
        self,
        doc_path: Union[str, Path],
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        pdf_path = self.convert_office_to_pdf(doc_path, output_dir)
        return self.parse_pdf(
            pdf_path=pdf_path, output_dir=output_dir, lang=lang, **kwargs
        )

    def parse_document(
        self,
        file_path: Union[str, Path],
        method: str = "auto",
        output_dir: Optional[str] = None,
        lang: Optional[str] = None,
        **kwargs,
    ) -> List[Dict[str, Any]]:
        del method
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(f"File does not exist: {file_path}")

        ext = file_path.suffix.lower()
        if ext == ".pdf":
            return self.parse_pdf(file_path, output_dir, lang=lang, **kwargs)
        if ext in self.IMAGE_FORMATS:
            return self.parse_image(file_path, output_dir, lang=lang, **kwargs)
        if ext in self.OFFICE_FORMATS:
            return self.parse_office_doc(file_path, output_dir, lang=lang, **kwargs)
        if ext in self.TEXT_FORMATS:
            return self.parse_text_file(file_path, output_dir, lang=lang, **kwargs)
        if ext in HTML_FILE_EXTENSIONS:
            raise html_requires_docling_error(file_path)

        raise ValueError(
            f"Unsupported file format: {ext}. "
            "PaddleOCR parser supports PDF, image, office, and text formats."
        )

    def check_installation(self) -> bool:
        try:
            self._require_paddleocr()
            return True
        except ImportError:
            return False


def _normalize_parser_name(name: str) -> str:
    """Normalize and validate a parser name for registry APIs."""
    if not isinstance(name, str):
        raise TypeError(
            f"parser name must be a non-empty string, got {type(name).__name__}"
        )
    normalized = name.strip().lower()
    if not normalized:
        raise ValueError("parser name must be a non-empty string")
    return normalized


# Custom parser registry for Bring-Your-Own-Parser support (see #151)
_CUSTOM_PARSERS: Dict[str, type] = {}


def register_parser(name: str, parser_class: type) -> None:
    """Register a custom parser class for use with RAGAnything.

    This enables the Bring-Your-Own-Parser pattern: users can integrate
    any document parser (e.g., Marker, Unstructured, Surya) by subclassing
    ``Parser`` and registering it here.

    Args:
        name: Unique identifier for the parser (e.g., "marker", "surya").
              Must not collide with built-in names ("mineru", "docling", "paddleocr").
        parser_class: A subclass of ``Parser`` that implements at least
                      ``parse_document``, ``check_installation``, and
                      optionally ``parse_pdf``, ``parse_image``, ``parse_office_doc``.
                      ``RAGAnything.parse_document`` passes HTML
                      (``.html``/``.htm``/``.xhtml``) only to an optional
                      ``parse_html(html_path, output_dir=None, **kwargs)`` and
                      raises ``ValueError`` without it; ``BatchParser``
                      discovers HTML only for suffixes listed in an
                      ``HTML_FORMATS`` attribute.

    Raises:
        TypeError: If *parser_class* is not a subclass of ``Parser``.
        ValueError: If *name* collides with a built-in parser name.

    Example::

        from raganything.parser import Parser, register_parser

        class MarkerParser(Parser):
            def check_installation(self) -> bool:
                try:
                    import marker
                    return True
                except ImportError:
                    return False

            def parse_pdf(self, pdf_path, output_dir="./output", method="auto", **kw):
                import marker
                # ... your implementation ...
                return content_list

            def parse_document(self, file_path, output_dir="./output", method="auto", **kw):
                return self.parse_pdf(pdf_path=file_path, output_dir=output_dir, method=method, **kw)

        register_parser("marker", MarkerParser)
    """
    normalized_name = _normalize_parser_name(name)
    if not isinstance(parser_class, type) or not issubclass(parser_class, Parser):
        raise TypeError(
            f"parser_class must be a subclass of Parser, got {parser_class!r}"
        )
    _BUILTIN_NAMES = {"mineru", "docling", "paddleocr"}
    if normalized_name in _BUILTIN_NAMES:
        raise ValueError(
            f"Cannot override built-in parser '{normalized_name}'. "
            f"Choose a different name for your custom parser."
        )
    _CUSTOM_PARSERS[normalized_name] = parser_class
    Parser.logger.info(
        "Registered custom parser: '%s' -> %s", normalized_name, parser_class.__name__
    )


def unregister_parser(name: str) -> None:
    """Remove a previously registered custom parser.

    Args:
        name: The parser name to remove.

    Raises:
        TypeError: If *name* is not a string.
        ValueError: If *name* is empty or only whitespace.
        KeyError: If no custom parser with that name is registered.
    """
    normalized_name = _normalize_parser_name(name)
    if normalized_name not in _CUSTOM_PARSERS:
        raise KeyError(f"No custom parser registered with name '{normalized_name}'")
    del _CUSTOM_PARSERS[normalized_name]
    Parser.logger.info("Unregistered custom parser: '%s'", normalized_name)


def list_parsers() -> Dict[str, str]:
    """Return a mapping of all available parser names to their class names.

    Returns:
        Dict mapping parser name to the fully-qualified class name.
        Includes both built-in and custom parsers.
    """
    result: Dict[str, str] = {
        "mineru": "MineruParser",
        "docling": "DoclingParser",
        "paddleocr": "PaddleOCRParser",
    }
    for name, cls in _CUSTOM_PARSERS.items():
        result[name] = cls.__name__
    return result


SUPPORTED_PARSERS = ("mineru", "docling", "paddleocr")


def get_supported_parsers() -> tuple:
    """Return all supported parser names including custom registered parsers."""
    return SUPPORTED_PARSERS + tuple(_CUSTOM_PARSERS.keys())


def get_parser(parser_type: str) -> Parser:
    """Get a parser instance by name.

    Checks built-in parsers first, then falls back to the custom parser
    registry populated via :func:`register_parser`.

    Args:
        parser_type: Parser name (e.g., "mineru", "docling", "paddleocr",
                     or any custom registered name).

    Returns:
        An instance of the requested parser.

    Raises:
        ValueError: If the parser name is not recognized.
    """
    parser_name = (parser_type or "mineru").strip().lower()
    if parser_name == "mineru":
        return MineruParser()
    if parser_name == "docling":
        return DoclingParser()
    if parser_name == "paddleocr":
        return PaddleOCRParser()
    # Check custom parser registry
    if parser_name in _CUSTOM_PARSERS:
        return _CUSTOM_PARSERS[parser_name]()
    raise ValueError(
        f"Unsupported parser type: {parser_type}. "
        f"Supported parsers: {', '.join(get_supported_parsers())}"
    )


def main():
    """
    Main function to run the document parser from command line
    """
    parser = argparse.ArgumentParser(
        description="Parse documents using MinerU 2.0, Docling, or PaddleOCR"
    )
    parser.add_argument("file_path", help="Path to the document to parse")
    parser.add_argument("--output", "-o", help="Output directory path")
    parser.add_argument(
        "--method",
        "-m",
        choices=["auto", "txt", "ocr"],
        default="auto",
        help="Parsing method (auto, txt, ocr)",
    )
    parser.add_argument(
        "--lang",
        "-l",
        help="Document language for OCR optimization (e.g., ch, en, ja)",
    )
    parser.add_argument(
        "--backend",
        "-b",
        choices=[
            "pipeline",
            "hybrid-auto-engine",
            "hybrid-http-client",
            "vlm-auto-engine",
            "vlm-http-client",
        ],
        default="pipeline",
        help="Parsing backend",
    )
    parser.add_argument(
        "--device",
        "-d",
        help="Inference device (e.g., cpu, cuda, cuda:0, npu, mps)",
    )
    parser.add_argument(
        "--source",
        choices=["huggingface", "modelscope", "local"],
        default="huggingface",
        help="Model source",
    )
    parser.add_argument(
        "--no-formula",
        action="store_true",
        help="Disable formula parsing",
    )
    parser.add_argument(
        "--no-table",
        action="store_true",
        help="Disable table parsing",
    )
    parser.add_argument(
        "--stats", action="store_true", help="Display content statistics"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check parser installation",
    )
    parser.add_argument(
        "--parser",
        default="mineru",
        help=(
            "Parser selection. Built-ins: mineru, docling, paddleocr. "
            "Custom parsers registered via register_parser() in the same "
            "Python process are also accepted when you integrate RAGAnything "
            "as a library. The standalone CLI itself only sees parsers that "
            "have already been registered in this process."
        ),
    )
    parser.add_argument(
        "--vlm_url",
        help="When the backend is `vlm-http-client`, you need to specify the server_url, for example:`http://127.0.0.1:30000`",
    )

    args = parser.parse_args()

    # Check installation if requested
    if args.check:
        doc_parser = get_parser(args.parser)
        if doc_parser.check_installation():
            print(f"✅ {args.parser.title()} is properly installed")
            return 0
        else:
            print(f"❌ {args.parser.title()} installation check failed")
            reason = getattr(doc_parser, "installation_error", None)
            if reason:
                print(reason)
            return 1

    try:
        # Parse the document
        doc_parser = get_parser(args.parser)
        content_list = doc_parser.parse_document(
            file_path=args.file_path,
            method=args.method,
            output_dir=args.output,
            lang=args.lang,
            backend=args.backend,
            device=args.device,
            source=args.source,
            formula=not args.no_formula,
            table=not args.no_table,
            vlm_url=args.vlm_url,
        )

        print(f"✅ Successfully parsed: {args.file_path}")
        print(f"📊 Extracted {len(content_list)} content blocks")

        # Display statistics if requested
        if args.stats:
            print("\n📈 Document Statistics:")
            print(f"Total content blocks: {len(content_list)}")

            # Count different types of content
            content_types = {}
            for item in content_list:
                if isinstance(item, dict):
                    content_type = item.get("type", "unknown")
                    content_types[content_type] = content_types.get(content_type, 0) + 1

            if content_types:
                print("\n📋 Content Type Distribution:")
                for content_type, count in sorted(content_types.items()):
                    print(f"  • {content_type}: {count}")

    except Exception as e:
        print(f"❌ Error: {str(e)}")
        return 1

    return 0


if __name__ == "__main__":
    exit(main())
