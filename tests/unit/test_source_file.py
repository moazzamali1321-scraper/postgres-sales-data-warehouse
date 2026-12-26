"""Unit tests for src/etl/source_file.py (file checks F01-F07, no database)."""

from __future__ import annotations

import hashlib

import pytest

from src.etl.source_file import (
    SourceFileError,
    check_readable,
    file_sha256,
    iter_csv,
    read_data_records,
    read_expected_checksum,
    scan_source,
    validate_header,
)
from src.etl.source_spec import EXPECTED_HEADER
from tests.csv_factory import HEADER, make_row, valid_rows, write_csv


def raises_code(code: str):
    class _Ctx:
        def __enter__(self):
            self.cm = pytest.raises(SourceFileError)
            self.info = self.cm.__enter__()
            return self.info

        def __exit__(self, *exc):
            handled = self.cm.__exit__(*exc)
            assert self.info.value.code == code, self.info.value
            return handled

    return _Ctx()


# ---- F01 / F02 ----


def test_missing_file_is_f01(tmp_path):
    with raises_code("F01"):
        check_readable(tmp_path / "nope.csv")


def test_directory_is_f01(tmp_path):
    with raises_code("F01"):
        check_readable(tmp_path)


def test_sha256_matches_hashlib(tmp_path):
    path = write_csv(tmp_path / "a.csv", valid_rows(3))
    assert file_sha256(path) == hashlib.sha256(path.read_bytes()).hexdigest()
    assert check_readable(path) == path.stat().st_size


@pytest.mark.parametrize(
    "content",
    ["{sha}  a.csv\n", "{sha} *a.csv", "{SHA}\n", "  {sha}  \n"],
    ids=["sha256sum", "binary-mode", "upper-case", "bare"],
)
def test_checksum_file_formats(tmp_path, content):
    path = write_csv(tmp_path / "a.csv", valid_rows(1))
    sha = file_sha256(path)
    (tmp_path / "a.csv.sha256").write_text(content.format(sha=sha, SHA=sha.upper()))
    assert read_expected_checksum(path) == sha


def test_no_checksum_file_returns_none(tmp_path):
    assert read_expected_checksum(write_csv(tmp_path / "a.csv", valid_rows(1))) is None


@pytest.mark.parametrize("content", ["", "abc  a.csv", "z" * 64, "0" * 63])
def test_malformed_checksum_file_is_f02(tmp_path, content):
    path = write_csv(tmp_path / "a.csv", valid_rows(1))
    (tmp_path / "a.csv.sha256").write_text(content)
    with raises_code("F02"):
        read_expected_checksum(path)


# ---- F04 header ----


def test_exact_header_passes():
    assert validate_header(list(EXPECTED_HEADER)) == list(EXPECTED_HEADER)


@pytest.mark.parametrize(
    "header",
    [
        None,
        [],
        HEADER[:-1],
        [*HEADER, "Extra"],
        [HEADER[1], HEADER[0], *HEADER[2:]],
        [h.lower() for h in HEADER],
        [HEADER[0] + " ", *HEADER[1:]],
    ],
    ids=["empty-file", "blank-line", "missing", "extra", "reordered", "case", "trailing-space"],
)
def test_wrong_header_is_f04(header):
    with raises_code("F04"):
        validate_header(header)


def test_utf8_bom_gives_a_hint(tmp_path):
    path = write_csv(tmp_path / "bom.csv", valid_rows(1), encoding="utf-8-sig")
    with raises_code("F04") as info:
        scan_source(path)
    assert "byte-order mark" in info.value.message
    assert info.value.header is not None


# ---- records, quoting, encoding ----


def test_record_and_line_numbers_with_embedded_newline(tmp_path):
    rows = [make_row(1), make_row(2, product_name='Two\r\nline "quoted", name'), make_row(3)]
    path = write_csv(tmp_path / "nl.csv", rows)
    records = list(read_data_records(path))
    assert [(r[0], r[1]) for r in records] == [(1, 2), (2, 4), (3, 5)]
    assert records[1][2][16] == 'Two\r\nline "quoted", name'
    assert all(len(r[2]) == 21 for r in records)


def test_values_are_not_trimmed_or_converted(tmp_path):
    path = write_csv(tmp_path / "raw.csv", [make_row(1, city="  Henderson ", postal_code="0123")])
    fields = next(read_data_records(path))[2]
    assert fields[9] == "  Henderson " and fields[11] == "0123"


def test_cp1252_characters_decode(tmp_path):
    path = write_csv(tmp_path / "cp.csv", [make_row(1, product_name="Café “Deluxe” – 10€")])
    assert next(read_data_records(path))[2][16] == "Café “Deluxe” – 10€"


def test_undefined_cp1252_byte_is_f03_with_line(tmp_path):
    path = write_csv(tmp_path / "bad.csv", valid_rows(3))
    data = path.read_bytes().split(b"\r\n")
    data[2] = data[2].replace(b"Claire", b"Cl\x8dire")
    path.write_bytes(b"\r\n".join(data))
    with raises_code("F03") as info:
        scan_source(path)
    assert info.value.details == {"line": 3, "byte": "0x8D"}


def test_nul_is_f06(tmp_path):
    path = write_csv(tmp_path / "nul.csv", valid_rows(2))
    path.write_bytes(path.read_bytes().replace(b"Kentucky", b"Kent\x00ucky", 1))
    with raises_code("F06"):
        scan_source(path)


def test_unclosed_quote_is_f07(tmp_path):
    path = write_csv(tmp_path / "q.csv", [*valid_rows(1), '2,"never closed'])
    with raises_code("F07"):
        scan_source(path)


def test_stray_quote_inside_field_is_f07(tmp_path):
    path = write_csv(tmp_path / "q2.csv", [*valid_rows(1), '2,"ab"c,x'])
    with raises_code("F07"):
        list(iter_csv(path))


def test_header_only_is_f05(tmp_path):
    with raises_code("F05"):
        scan_source(write_csv(tmp_path / "h.csv", []))


def test_zero_byte_file_is_f04(tmp_path):
    path = tmp_path / "zero.csv"
    path.write_bytes(b"")
    with raises_code("F04"):
        scan_source(path)


def test_scan_counts_malformed_records_without_failing(tmp_path):
    rows = [*valid_rows(3), make_row(4)[:20], "", make_row(6) + ["x"]]
    scan = scan_source(write_csv(tmp_path / "m.csv", rows))
    assert scan.rows_read == 6
    assert scan.field_counts == {21: 3, 20: 1, 0: 1, 22: 1}
    assert scan.header == HEADER


def test_lf_only_file_reads_the_same(tmp_path):
    crlf = write_csv(tmp_path / "crlf.csv", valid_rows(3))
    lf = tmp_path / "lf.csv"
    lf.write_bytes(crlf.read_bytes().replace(b"\r\n", b"\n"))
    assert [r[2] for r in read_data_records(lf)] == [r[2] for r in read_data_records(crlf)]
