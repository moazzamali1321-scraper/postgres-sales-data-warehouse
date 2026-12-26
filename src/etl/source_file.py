"""Source file checks (F01-F07), SHA-256 and streaming CSV record reading.

The file is only ever opened for reading. Records are decoded line by line as
Windows-1252 (so a bad byte is reported with its line number), checked for NUL
characters (PostgreSQL cannot store them), and parsed with ``csv`` in strict
mode. Records of any field count are returned unchanged; deciding whether a
record is valid happens later in SQL.
"""

from __future__ import annotations

import csv
import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from src.etl.source_spec import EXPECTED_HEADER, SOURCE_ENCODING

_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_UTF8_BOM_AS_CP1252 = "\u00ef\u00bb\u00bf"  # EF BB BF decoded as Windows-1252


class SourceFileError(Exception):
    """A blocking file-level check failed."""

    def __init__(self, code: str, message: str, details: dict | None = None, header: list[str] | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}
        self.header = header


@dataclass
class SourceScan:
    """Result of a full read-only scan of a source file."""

    header: list[str]
    rows_read: int
    field_counts: dict[int, int] = field(default_factory=dict)


def file_sha256(path: Path, chunk_size: int = 1 << 20) -> str:
    """Lowercase hex SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checksum_path(path: Path) -> Path:
    """Sibling checksum file: ``<file>.sha256``."""
    return path.with_name(path.name + ".sha256")


def read_expected_checksum(path: Path) -> str | None:
    """Expected SHA-256 from ``<file>.sha256`` (``sha256sum`` format), or None if absent.

    Raises:
        SourceFileError: F02 if the checksum file exists but is malformed.
    """
    sidecar = checksum_path(path)
    if not sidecar.is_file():
        return None
    text = sidecar.read_text(encoding="ascii", errors="replace").strip()
    token = text.split()[0].lower() if text else ""
    if not _SHA256_PATTERN.fullmatch(token):
        raise SourceFileError("F02", f"Checksum file {sidecar.name} is malformed")
    return token


def check_readable(path: Path) -> int:
    """F01: the file exists, is a regular file and can be opened. Returns its size."""
    if not path.is_file():
        raise SourceFileError("F01", f"Source file not found: {path}")
    try:
        with path.open("rb"):
            pass
        return path.stat().st_size
    except OSError as exc:
        raise SourceFileError("F01", f"Source file cannot be read: {exc.strerror or exc}") from None


def _decoded_lines(path: Path) -> Iterator[str]:
    """Yield decoded lines (with their line endings), raising F03/F06 with line numbers."""
    with path.open("rb") as handle:
        for line_no, raw_line in enumerate(handle, start=1):
            try:
                text = raw_line.decode(SOURCE_ENCODING)
            except UnicodeDecodeError as exc:
                byte = raw_line[exc.start]
                raise SourceFileError(
                    "F03",
                    f"Line {line_no}: byte 0x{byte:02X} cannot be decoded as Windows-1252",
                    {"line": line_no, "byte": f"0x{byte:02X}"},
                ) from None
            if "\x00" in text:
                raise SourceFileError("F06", f"Line {line_no}: contains a NUL character", {"line": line_no})
            yield text


def iter_csv(path: Path) -> Iterator[tuple[int, list[str]]]:
    """Yield ``(line_no, fields)`` for every CSV record, header included.

    ``line_no`` is the line on which the record ends.
    """
    reader = csv.reader(_decoded_lines(path), strict=True)
    while True:
        try:
            fields = next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            raise SourceFileError(
                "F07", f"Line {reader.line_num}: CSV structure error ({exc})", {"line": reader.line_num}
            ) from None
        yield reader.line_num, fields


def validate_header(header: list[str] | None) -> list[str]:
    """F04: the header must equal the 21 expected names, in order, exactly."""
    if header is None:
        raise SourceFileError("F04", "File is empty: no header record")
    if header == list(EXPECTED_HEADER):
        return header
    hint = ""
    if header and header[0].startswith((_UTF8_BOM_AS_CP1252, "\ufeff")):
        hint = " The file starts with a UTF-8 byte-order mark; it is not a Windows-1252 file."
    missing = [name for name in EXPECTED_HEADER if name not in header]
    unexpected = [name for name in header if name not in EXPECTED_HEADER]
    raise SourceFileError(
        "F04",
        f"Header does not match the expected 21 columns.{hint}",
        {"expected": list(EXPECTED_HEADER), "found": header, "missing": missing, "unexpected": unexpected},
        header=header,
    )


def read_data_records(path: Path) -> Iterator[tuple[int, int, list[str]]]:
    """Yield ``(record_no, line_no, fields)`` for data records (header validated and skipped)."""
    records = iter_csv(path)
    first = next(records, None)
    validate_header(first[1] if first else None)
    for record_no, (line_no, fields) in enumerate(records, start=1):
        yield record_no, line_no, fields


def scan_source(path: Path) -> SourceScan:
    """Read the whole file once without storing it: F03, F04, F05, F06 and F07.

    Returns:
        The header and an independent count of data records (used by B01).
    """
    records = iter_csv(path)
    first = next(records, None)
    header = validate_header(first[1] if first else None)
    rows_read = 0
    field_counts: dict[int, int] = {}
    for _, fields in records:
        rows_read += 1
        field_counts[len(fields)] = field_counts.get(len(fields), 0) + 1
    if rows_read == 0:
        raise SourceFileError("F05", "The file has a header but no data records", header=header)
    return SourceScan(header=header, rows_read=rows_read, field_counts=field_counts)
