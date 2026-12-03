"""Check and normalize the values of each row.

One function per column type. Each gets the cell text and returns
(normalized value, error message or None). "Normalized" means small automatic
fixes, such as a decimal comma turned into a dot.

A new type is a new function plus an entry in CHECKS. Beyond its type, any
column can carry a `pattern` (a regular expression the whole value must match)
in the config, which needs no code at all.
"""

import re
from dataclasses import dataclass

from csv2np.table import LINE

ORCID_PREFIX = "https://orcid.org/"


@dataclass
class Problem:
    line: int | None  # line in the CSV file, None if it concerns the whole file
    level: str  # "ERROR" (row is not used) or "WARNING"
    message: str

    def __str__(self):
        where = f"line {self.line}" if self.line else "file"
        return f"[{self.level}] {where}: {self.message}"


def check_text(value):
    return value, None


def check_datetime(value):
    pattern = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?"
    if not re.fullmatch(pattern, value):
        return value, "not an XSD dateTime (expected e.g. 2026-09-13T12:00:00)"
    return value, None


def check_url(value):
    if not re.fullmatch(r"https?://\S+", value):
        return value, "not a URL (must start with http:// or https://, no spaces)"
    return value, None


def orcid_checksum_ok(orcid):
    """ORCID check digit (ISO 7064 Mod 11-2)."""
    digits = orcid.replace("-", "")
    total = 0
    for ch in digits[:-1]:
        total = (total + int(ch)) * 2
    result = (12 - total % 11) % 11
    return digits[-1] == ("X" if result == 10 else str(result))


def check_orcid(value):
    """Accepts '0000-0002-1825-0097' and 'https://orcid.org/0000-0002-1825-0097', returns the URL."""
    bare = re.sub(r"^https?://orcid\.org/", "", value)
    if not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", bare):
        return value, "not an ORCID (expected e.g. 0000-0002-1825-0097)"
    if not orcid_checksum_ok(bare):
        return value, "ORCID has the right format but an invalid check digit (typo?)"
    return ORCID_PREFIX + bare, None


def check_number(value):
    value = value.replace(",", ".").replace(" ", "")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", value):
        return value, "not a number"
    return value, None


def check_latitude(value):
    value, error = check_number(value)
    if error:
        return value, "not a number (expected decimal degrees, e.g. 46.739539)"
    if not -90 <= float(value) <= 90:
        return value, "latitude must be between -90 and 90"
    return value, None


def check_longitude(value):
    value, error = check_number(value)
    if error:
        return value, "not a number (expected decimal degrees, e.g. 12.974819)"
    if not -180 <= float(value) <= 180:
        return value, "longitude must be between -180 and 180"
    return value, None


CHECKS = {
    "text": check_text,
    "number": check_number,
    "latitude": check_latitude,
    "longitude": check_longitude,
    "datetime": check_datetime,
    "url": check_url,
    "orcid": check_orcid,
}


def with_sign(number_text):
    """'46.7' -> '+46.7', '-3.2' stays '-3.2'."""
    return number_text if number_text.startswith(("+", "-")) else "+" + number_text


def build_derived(derived, row):
    """Build a value from other (already checked) columns."""
    if "coordinates" in derived:
        parts = derived["coordinates"]
        latitude = row.get(parts["latitude"], "")
        longitude = row.get(parts["longitude"], "")
        if not latitude or not longitude:
            return ""
        altitude = row.get(parts.get("altitude", ""), "")
        return with_sign(latitude) + with_sign(longitude) + (with_sign(altitude) if altitude else "")
    raise ValueError(f"unknown kind of derived value: {derived}")


def validate(column_names, rows, config):
    """Check all rows against the config.

    Returns (good_rows, problems). good_rows holds the normalized rows without
    any ERROR, including the derived values.
    """
    problems = []

    missing = [col["name"] for col in config["columns"] if col["name"] not in column_names]
    if missing:
        for name in missing:
            problems.append(Problem(None, "ERROR", f"column '{name}' is missing in the CSV"))
        return [], problems

    for col in config["columns"]:
        if col.get("type", "text") not in CHECKS:
            problems.append(Problem(None, "ERROR", f"column '{col['name']}' has the unknown type '{col['type']}'"))
    if problems:
        return [], problems

    configured = {col["name"] for col in config["columns"]}
    for name in column_names:
        if name not in configured:
            problems.append(Problem(None, "WARNING", f"column '{name}' is not used by this template"))

    good_rows = []
    seen = {}  # column name -> {value: line where it was first seen}

    def note_duplicate(spec, value, line):
        first = seen.setdefault(spec["name"], {}).setdefault(value, line)
        if first == line:
            return False
        if spec.get("unique") or spec["name"] == config.get("id_column"):
            problems.append(Problem(line, "ERROR", f"'{spec['name']}' has the same value as line {first}"))
            return True
        if spec.get("warn_duplicates"):
            problems.append(Problem(line, "WARNING", f"'{spec['name']}' ({value}) is identical to line {first}"))
        return False

    for row in rows:
        line = row[LINE]
        normalized = {LINE: line}
        has_error = False

        for col in config["columns"]:
            name = col["name"]
            value = row.get(name, "")
            if not value:
                if col.get("required"):
                    problems.append(Problem(line, "ERROR", f"'{name}' is required but empty"))
                    has_error = True
                normalized[name] = ""
                continue

            value, error = CHECKS[col.get("type", "text")](value)
            if not error and "pattern" in col and not re.fullmatch(col["pattern"], value):
                error = col.get("pattern_hint", f"does not match the pattern {col['pattern']}")
            if error:
                problems.append(Problem(line, "ERROR", f"'{name}': {error} (value: {value})"))
                has_error = True
            elif note_duplicate(col, value, line):
                has_error = True
            normalized[name] = value

        if has_error:
            continue
        for derived in config["derived"]:
            value = build_derived(derived, normalized)
            normalized[derived["name"]] = value
            if value:
                note_duplicate(derived, value, line)
        good_rows.append(normalized)

    return good_rows, problems
