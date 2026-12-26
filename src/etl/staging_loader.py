"""Stream every parsed source record into ``staging.stg_sales_raw`` with COPY.

Each record is stored as a JSON array of its decoded fields, exactly as parsed
(no trimming), so records of any field count are preserved. Memory use stays
flat: records are read and written one at a time.
"""

from __future__ import annotations

import json
from pathlib import Path

import psycopg

from src.etl.source_file import read_data_records

COPY_SQL = "COPY staging.stg_sales_raw (batch_id, source_record_no, source_line_no, raw_record) FROM STDIN"


def copy_raw_records(conn: psycopg.Connection, batch_id: int, path: Path) -> int:
    """COPY all data records of ``path`` for ``batch_id``; returns the number written.

    Runs inside the caller's transaction; nothing is committed here.
    """
    written = 0
    with conn.cursor() as cur, cur.copy(COPY_SQL) as copy:
        for record_no, line_no, fields in read_data_records(path):
            copy.write_row((batch_id, record_no, line_no, json.dumps(fields, ensure_ascii=False)))
            written += 1
    return written
