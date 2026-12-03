"""Structural CSV/row validation and pluggable per-template validation hooks."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from csv_to_nanopublications.builder import compute_derived_value
from csv_to_nanopublications.config import ColumnSpec, TemplateConfig, expand_iri
from csv_to_nanopublications.reader import CSVRow

Severity = Literal["ERROR", "WARNING", "INFO"]
ColumnValidatorFn = Callable[[str, ColumnSpec], tuple[str, str | None]]

_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


class ValidationIssue(BaseModel):
    """Single validation diagnostic tied to a header or CSV row."""

    row_number: int | None = None
    row_id: str | None = None
    column: str | None = None
    level: Severity
    message: str


class RowValidationResult(BaseModel):
    """Validation outcome and normalized values for one CSV row."""

    row_number: int
    row_id: str
    values: dict[str, str]
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """Return True if no ERROR-level issues were emitted for this row."""
        return not any(issue.level == "ERROR" for issue in self.issues)


class RowValidator(Protocol):
    """Protocol for pluggable CSV header and row validators."""

    def validate_headers(
        self,
        headers: Sequence[str],
        config: TemplateConfig,
    ) -> list[ValidationIssue]:
        """Validate CSV column headers against the template configuration."""

    def validate_row(
        self,
        row: CSVRow,
        config: TemplateConfig,
    ) -> RowValidationResult:
        """Validate and normalize a single CSV row."""


def _normalize_number(value: str) -> tuple[str, str | None]:
    normalized = value.strip().replace(",", ".").replace(" ", "")
    if not _NUMBER_RE.match(normalized):
        return value, f"not a valid decimal number: {value!r}"
    numeric = float(normalized)
    if not math.isfinite(numeric):
        return value, f"number is not finite: {value!r}"
    return normalized, None


def _validate_latitude(value: str) -> tuple[str, str | None]:
    normalized, err = _normalize_number(value)
    if err is not None:
        return value, err
    lat = float(normalized)
    if lat < -90.0 or lat > 90.0:
        return normalized, f"latitude {lat} is outside [-90, 90]"
    return normalized, None


def _validate_longitude(value: str) -> tuple[str, str | None]:
    normalized, err = _normalize_number(value)
    if err is not None:
        return value, err
    lon = float(normalized)
    if lon < -180.0 or lon > 180.0:
        return normalized, f"longitude {lon} is outside [-180, 180]"
    return normalized, None


class StructuralValidator:
    """Minimal v1 structural validator with clean extension hooks for per-type rules."""

    def __init__(
        self,
        *,
        column_validators: Mapping[str, ColumnValidatorFn] | None = None,
    ) -> None:
        self._column_validators: dict[str, ColumnValidatorFn] = dict(column_validators or {})
        self._seen_columns: dict[str, dict[str, int]] = {}
        self._seen_derived: dict[str, dict[str, int]] = {}

    def validate_headers(
        self,
        headers: Sequence[str],
        config: TemplateConfig,
    ) -> list[ValidationIssue]:
        """Check for missing required/optional columns and extra unused CSV columns."""
        issues: list[ValidationIssue] = []
        header_set = set(headers)
        configured_names = {col.name for col in config.columns}

        for col in config.columns:
            if col.name not in header_set:
                level: Severity = "ERROR" if col.required else "WARNING"
                issues.append(
                    ValidationIssue(
                        column=col.name,
                        level=level,
                        message=f"Column '{col.name}' declared in template is missing from CSV.",
                    )
                )

        for col_name in headers:
            if col_name not in configured_names:
                issues.append(
                    ValidationIssue(
                        column=col_name,
                        level="INFO",
                        message=f"CSV column '{col_name}' is not used by template '{config.name}'.",
                    )
                )

        return issues

    def validate_row(
        self,
        row: CSVRow,
        config: TemplateConfig,
    ) -> RowValidationResult:
        """Check required presence, numeric/IRI syntax, uniqueness, and derived fields."""
        issues: list[ValidationIssue] = []
        normalized: dict[str, str] = {}
        iri_cols = config.iri_columns()
        coord_errors: set[str] = set()

        for col in config.columns:
            raw_val = row.values.get(col.name, "").strip()
            if raw_val == "":
                if col.required:
                    issues.append(
                        ValidationIssue(
                            row_number=row.row_number,
                            row_id=row.row_id,
                            column=col.name,
                            level="ERROR",
                            message=f"Required column '{col.name}' is empty.",
                        )
                    )
                    coord_errors.add(col.name)
                normalized[col.name] = ""
                continue

            val = raw_val
            err: str | None = None

            if col.type == "number":
                val, err = _normalize_number(val)
            elif col.type == "latitude":
                val, err = _validate_latitude(val)
            elif col.type == "longitude":
                val, err = _validate_longitude(val)

            if err is None and (col.name in iri_cols or col.type == "url"):
                try:
                    expand_iri(val, config.prefixes)
                except ValueError as exc:
                    err = str(exc)

            if err is None and col.type in self._column_validators:
                val, err = self._column_validators[col.type](val, col)

            if err is not None:
                issues.append(
                    ValidationIssue(
                        row_number=row.row_number,
                        row_id=row.row_id,
                        column=col.name,
                        level="ERROR",
                        message=f"Column '{col.name}': {err}",
                    )
                )
                coord_errors.add(col.name)

            seen_for_col = self._seen_columns.setdefault(col.name, {})
            if val in seen_for_col:
                first_line = seen_for_col[val]
                if col.unique:
                    issues.append(
                        ValidationIssue(
                            row_number=row.row_number,
                            row_id=row.row_id,
                            column=col.name,
                            level="ERROR",
                            message=f"Duplicate value {val!r} in unique column '{col.name}' (first seen on line {first_line}).",
                        )
                    )
                elif col.warn_duplicates:
                    issues.append(
                        ValidationIssue(
                            row_number=row.row_number,
                            row_id=row.row_id,
                            column=col.name,
                            level="WARNING",
                            message=f"Duplicate value {val!r} in column '{col.name}' (first seen on line {first_line}).",
                        )
                    )
            else:
                seen_for_col[val] = row.row_number

            normalized[col.name] = val

        for derived in config.derived:
            coords = derived.coordinates
            source_cols = {coords.latitude, coords.longitude}
            if coords.altitude is not None:
                source_cols.add(coords.altitude)

            if source_cols & coord_errors:
                normalized[derived.name] = ""
                continue

            derived_val = compute_derived_value(derived, normalized)
            normalized[derived.name] = derived_val
            if derived_val == "":
                continue

            seen_for_derived = self._seen_derived.setdefault(derived.name, {})
            if derived_val in seen_for_derived:
                first_line = seen_for_derived[derived_val]
                if derived.warn_duplicates:
                    issues.append(
                        ValidationIssue(
                            row_number=row.row_number,
                            row_id=row.row_id,
                            column=derived.name,
                            level="WARNING",
                            message=f"Derived '{derived.name}' ({derived_val}) is identical to line {first_line}.",
                        )
                    )
            else:
                seen_for_derived[derived_val] = row.row_number

        return RowValidationResult(
            row_number=row.row_number,
            row_id=row.row_id,
            values=normalized,
            issues=issues,
        )
