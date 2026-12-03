"""Tests for stdlib CSV reader handling BOM, delimiters, whitespace, and Excel quirks."""

from __future__ import annotations

from pathlib import Path

import pytest

from csv_to_nanopublications.reader import CSVReadError, detect_delimiter, read_csv

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_read_example_sample_csv() -> None:
    headers, rows_iter = read_csv(REPO_ROOT / "exampleSample.csv")
    rows = list(rows_iter)

    assert len(headers) == 19
    assert headers[0] == "DateTimeXSD"
    assert headers[-1] == "collector"
    assert len(rows) == 1
    assert rows[0].row_number == 2
    assert rows[0].row_id == "line-2"
    assert rows[0].values["hasSamplingPermit"] == "ABC123"
    assert rows[0].values["sampleLocationX"] == "46.857222"


def test_read_utf8_bom_semicolon_excel_csv(tmp_path: Path) -> None:
    csv_content = (
        "\ufeff  UUID ; DateTimeXSD ; sampleLocationX ; sampleLocationY ; ; \r\n"
        "id-1 ; 2026-09-24T12:00:00 ; 46,857222 ; 12,860833 ; ; \r\n"
        " ; ; ; ; ; \r\n"
        "id-2 ; 2026-09-25T12:00:00 ; -12,5 ; 10,2 ; ; \r\n"
    )
    csv_file = tmp_path / "german_excel.csv"
    csv_file.write_bytes(csv_content.encode("utf-8"))

    headers, rows_iter = read_csv(csv_file, id_column="UUID")
    rows = list(rows_iter)

    assert headers == ["UUID", "DateTimeXSD", "sampleLocationX", "sampleLocationY"]
    assert len(rows) == 2
    assert rows[0].row_number == 2
    assert rows[0].row_id == "id-1"
    assert rows[0].values["sampleLocationX"] == "46,857222"
    # Blank line 3 is skipped while line 4 preserves exact Excel line number
    assert rows[1].row_number == 4
    assert rows[1].row_id == "id-2"


def test_detect_delimiter_variants() -> None:
    assert detect_delimiter("a,b,c\n1,2,3") == ","
    assert detect_delimiter("a;b;c\n1;2;3") == ";"
    assert detect_delimiter("a\tb\tc\n1\t2\t3") == "\t"


def test_duplicate_headers_raise_error(tmp_path: Path) -> None:
    csv_file = tmp_path / "dup.csv"
    csv_file.write_text("colA,colA\n1,2\n", encoding="utf-8")

    with pytest.raises(CSVReadError, match="duplicate"):
        read_csv(csv_file)
