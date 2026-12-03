"""Streaming CSV reader with Excel UTF-8 BOM and delimiter resilience."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

_CANDIDATE_DELIMITERS = (",", ";", "\t")


class CSVReadError(ValueError):
    """Raised when a CSV input cannot be read or has malformed headers/structure."""


@dataclass(frozen=True)
class CSVRow:
    """Single normalized CSV data row with its 1-based Excel line number."""

    row_number: int
    row_id: str
    values: dict[str, str]


def detect_delimiter(sample_text: str) -> str:
    """Detect the CSV delimiter (``,``, ``;``, or ``\\t``) from a text sample."""
    non_empty_lines = [line for line in sample_text.splitlines() if line.strip()]
    if not non_empty_lines:
        return ","

    header_line = non_empty_lines[0]
    counts: dict[str, int] = {}
    for delim in _CANDIDATE_DELIMITERS:
        parsed = next(csv.reader([header_line], delimiter=delim), [])
        non_empty_cols = [cell.strip() for cell in parsed if cell.strip()]
        counts[delim] = len(non_empty_cols)

    best_count = max(counts.values())
    winners = [delim for delim, count in counts.items() if count == best_count]
    if best_count > 1 and len(winners) == 1:
        return winners[0]

    try:
        sniffed = csv.Sniffer().sniff(sample_text, delimiters="".join(_CANDIDATE_DELIMITERS))
        if sniffed.delimiter in _CANDIDATE_DELIMITERS:
            return sniffed.delimiter
    except csv.Error:
        pass

    return winners[0] if best_count > 1 else ","


def _normalize_headers(raw_header: list[str]) -> list[str]:
    stripped = [col.strip() for col in raw_header]
    while stripped and stripped[-1] == "":
        stripped.pop()

    if not stripped:
        raise CSVReadError("CSV header row is empty.")

    for idx, name in enumerate(stripped, start=1):
        if name == "":
            raise CSVReadError(f"CSV header contains an empty column name at position {idx}.")

    seen: set[str] = set()
    duplicates: list[str] = []
    for name in stripped:
        if name in seen:
            duplicates.append(name)
        seen.add(name)
    if duplicates:
        raise CSVReadError(
            f"CSV header contains duplicate column name(s): {', '.join(sorted(set(duplicates)))}"
        )

    return stripped


def read_csv(
    path: Path | str,
    *,
    id_column: str | None = None,
    delimiter: str | None = None,
) -> tuple[list[str], Iterator[CSVRow]]:
    """Read CSV headers eagerly and return a lazy streaming iterator over non-empty rows."""
    csv_path = Path(path)
    if not csv_path.is_file():
        raise CSVReadError(f"CSV file not found: '{csv_path}'")

    if delimiter is not None:
        resolved_delim = "\t" if delimiter == "tab" else delimiter
        if len(resolved_delim) != 1:
            raise CSVReadError(f"CSV delimiter must be a single character; got {delimiter!r}")
    else:
        try:
            with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
                sample = f.read(8192)
        except (OSError, UnicodeDecodeError) as exc:
            raise CSVReadError(f"Could not read CSV file '{csv_path}': {exc}") from exc
        resolved_delim = detect_delimiter(sample)

    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=resolved_delim)
            raw_header = next(reader, None)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise CSVReadError(f"Failed to parse header of '{csv_path}': {exc}") from exc

    if raw_header is None:
        raise CSVReadError(f"CSV file '{csv_path}' is empty.")

    headers = _normalize_headers(raw_header)
    col_count = len(headers)

    def _row_iterator() -> Iterator[CSVRow]:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=resolved_delim)
            next(reader, None)  # skip header already validated above
            for line_number, raw_row in enumerate(reader, start=2):
                cleaned = [cell.strip() for cell in raw_row]
                if not any(cleaned):
                    continue

                if len(cleaned) > col_count:
                    extra_non_empty = [cell for cell in cleaned[col_count:] if cell != ""]
                    if extra_non_empty:
                        raise CSVReadError(
                            f"Line {line_number} in '{csv_path}' has {len(cleaned)} columns, "
                            f"exceeding the {col_count} header columns with non-empty data."
                        )
                    cleaned = cleaned[:col_count]
                elif len(cleaned) < col_count:
                    cleaned.extend([""] * (col_count - len(cleaned)))

                values = dict(zip(headers, cleaned))
                if id_column and values.get(id_column, "") != "":
                    row_id = values[id_column]
                else:
                    row_id = f"line-{line_number}"

                yield CSVRow(row_number=line_number, row_id=row_id, values=values)

    return headers, _row_iterator()
