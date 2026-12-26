"""Build small synthetic Superstore-format CSV files for tests.

Rows are based on source Row ID 1, so every value is realistic and valid unless
a test overrides it. Files are written as Windows-1252 with CRLF line endings,
like the real source. A row may also be a ``str`` that is written verbatim as
one raw line (for blank lines or broken quoting).
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from pathlib import Path

from src.database.schema_spec import STAGING_FIELD_COLUMNS
from src.etl.source_spec import EXPECTED_HEADER

HEADER: list[str] = list(EXPECTED_HEADER)
BASE_ROW: dict[str, str] = dict(
    zip(
        STAGING_FIELD_COLUMNS,
        [
            "1", "CA-2016-152156", "11/8/2016", "11/11/2016", "Second Class", "CG-12520", "Claire Gute",
            "Consumer", "United States", "Henderson", "Kentucky", "42420", "South", "FUR-BO-10001798",
            "Furniture", "Bookcases", "Bush Somerset Collection Bookcase", "261.96", "2", "0", "41.9136",
        ],
        strict=True,
    )
)


def make_row(row_id: int | str, /, **overrides: str) -> list[str]:
    """A valid 21-field record with the given Row ID and column overrides (by staging name)."""
    unknown = set(overrides) - set(BASE_ROW)
    if unknown:
        raise KeyError(f"Unknown column(s): {sorted(unknown)}")
    values = {**BASE_ROW, "row_id": str(row_id), **overrides}
    return [values[column] for column in STAGING_FIELD_COLUMNS]


def valid_rows(count: int, start: int = 1) -> list[list[str]]:
    """``count`` valid records with consecutive Row IDs."""
    return [make_row(start + i) for i in range(count)]


def write_csv(
    path: Path,
    rows: Sequence[Sequence[str] | str],
    header: Sequence[str] | None = HEADER,
    encoding: str = "cp1252",
) -> Path:
    """Write a CSV file (CRLF). ``str`` rows are written verbatim as one line."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    if header is not None:
        writer.writerow(header)
    for row in rows:
        if isinstance(row, str):
            buffer.write(row + "\r\n")
        else:
            writer.writerow(row)
    path.write_bytes(buffer.getvalue().encode(encoding))
    return path
