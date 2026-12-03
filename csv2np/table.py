"""Read the CSV file into a list of rows."""

import csv
import io

LINE = "_line"  # key under which each row keeps its line number in the file


def read_rows(path):
    """Return (column names, rows). Each row is a dict {column name: stripped text}.

    Comma, semicolon and tab separated files all work: the separator is the one
    that occurs most often in the header line. Empty rows and columns without a
    name (as Excel likes to add) are dropped.
    """
    with open(path, encoding="utf-8-sig", newline="") as f:
        text = f.read()

    header = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=header.count)

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    names = [name.strip() for name in next(reader, [])]

    rows = []
    for cells in reader:
        row = {name: cell.strip() for name, cell in zip(names, cells) if name}
        if any(row.values()):
            row[LINE] = reader.line_num
            rows.append(row)
    return [name for name in names if name], rows
