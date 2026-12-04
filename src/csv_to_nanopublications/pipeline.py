"""Batch orchestration pipeline with structured reporting and incremental manifests."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from csv_to_nanopublications.auth import SigningAuth, load_credentials
from csv_to_nanopublications.builder import build_nanopub
from csv_to_nanopublications.config import TemplateConfig, load_config
from csv_to_nanopublications.labels import LabelResolver, OlsLabelResolver, resolve_row_labels
from csv_to_nanopublications.publisher import PublishMode, PublishSafetyError, process_nanopub
from csv_to_nanopublications.reader import read_csv
from csv_to_nanopublications.validator import RowValidator, StructuralValidator, ValidationIssue

RowStatus = Literal[
    "exported_unsigned",
    "exported_signed",
    "published_test",
    "published_live",
    "skipped_already_published",
    "validation_error",
    "publish_error",
]

_CSV_MANIFEST_FIELDS = (
    "row_number",
    "row_id",
    "row_hash",
    "status",
    "nanopub_uri",
    "trig_path",
    "error",
)


def compute_row_hash(row_values: Mapping[str, str], config: TemplateConfig) -> str:
    """Compute a deterministic SHA-256 hash over template assertion URI and ordered column values."""
    payload = {
        "template": config.templates.assertion,
        "values": {col.name: row_values.get(col.name, "") for col in config.columns},
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class RowResult(BaseModel):
    """Structured per-row execution outcome."""

    row_number: int
    row_id: str
    row_hash: str
    status: RowStatus
    nanopub_uri: str | None = None
    trig_path: str | None = None
    error: str | None = None
    issues: list[ValidationIssue] = Field(default_factory=list)


class BatchReport(BaseModel):
    """Aggregate report and per-row manifest for a batch execution."""

    template_name: str
    mode: PublishMode
    can_sign: bool
    signer_orcid: str
    total_rows: int = 0
    processed_rows: int = 0
    succeeded_rows: int = 0
    skipped_rows: int = 0
    failed_rows: int = 0
    header_issues: list[ValidationIssue] = Field(default_factory=list)
    results: list[RowResult] = Field(default_factory=list)
    manifest_paths: list[str] = Field(default_factory=list)

    @property
    def has_header_errors(self) -> bool:
        """Return True if any CSV header validation issue is an ERROR."""
        return any(issue.level == "ERROR" for issue in self.header_issues)

    def write_manifest_jsonl(self, path: Path | str) -> Path:
        """Write all row results to a JSON Lines manifest file."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8") as f:
            for item in self.results:
                f.write(item.model_dump_json() + "\n")
        return dest

    def write_manifest_csv(self, path: Path | str) -> Path:
        """Write all row results to a flat CSV manifest file."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(_CSV_MANIFEST_FIELDS))
            writer.writeheader()
            for item in self.results:
                writer.writerow(
                    {
                        "row_number": item.row_number,
                        "row_id": item.row_id,
                        "row_hash": item.row_hash,
                        "status": item.status,
                        "nanopub_uri": item.nanopub_uri or "",
                        "trig_path": item.trig_path or "",
                        "error": item.error or "",
                    }
                )
        return dest


def _safe_filename_part(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")
    return (cleaned or "row")[:40]


def _load_published_keys(manifest_path: Path, use_id_column: bool) -> tuple[set[str], set[str]]:
    seen_hashes: set[str] = set()
    seen_ids: set[str] = set()
    if not manifest_path.is_file():
        return seen_hashes, seen_ids

    if manifest_path.suffix.lower() == ".csv":
        with manifest_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("status") == "published_live":
                    if row.get("row_hash"):
                        seen_hashes.add(row["row_hash"])
                    if use_id_column and row.get("row_id"):
                        seen_ids.add(row["row_id"])
    else:
        with manifest_path.open("r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    entry = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if entry.get("status") == "published_live":
                    if entry.get("row_hash"):
                        seen_hashes.add(entry["row_hash"])
                    if use_id_column and entry.get("row_id"):
                        seen_ids.add(entry["row_id"])

    return seen_hashes, seen_ids


def _resolve_manifest_targets(
    output_dir: Path | None,
    manifest_path: Path | None,
) -> list[Path]:
    targets: list[Path] = []
    if manifest_path is not None:
        targets.append(manifest_path)
    elif output_dir is not None:
        targets.append(output_dir / "batch_manifest.jsonl")
        targets.append(output_dir / "batch_manifest.csv")
    return targets


def _persist_manifest_step(
    target: Path,
    result: RowResult,
    *,
    is_new_file: bool,
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix.lower() == ".csv":
        mode = "w" if is_new_file else "a"
        with target.open(mode, encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(_CSV_MANIFEST_FIELDS))
            if is_new_file:
                writer.writeheader()
            writer.writerow(
                {
                    "row_number": result.row_number,
                    "row_id": result.row_id,
                    "row_hash": result.row_hash,
                    "status": result.status,
                    "nanopub_uri": result.nanopub_uri or "",
                    "trig_path": result.trig_path or "",
                    "error": result.error or "",
                }
            )
    else:
        mode = "w" if is_new_file else "a"
        with target.open(mode, encoding="utf-8") as f:
            f.write(result.model_dump_json() + "\n")


def run_pipeline(
    config_path: Path | str,
    csv_path: Path | str,
    *,
    credentials_path: Path | str | None = None,
    auth: SigningAuth | None = None,
    mode: PublishMode = PublishMode.DRY_RUN,
    output_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
    limit: int | None = None,
    delimiter: str | None = None,
    confirm_live_publish: bool = False,
    force_republish: bool = False,
    rate_limit_seconds: float = 0.0,
    validator: RowValidator | None = None,
    resolve_labels: bool = True,
    label_cache_path: Path | str | None = None,
    strict_labels: bool = False,
    label_resolver: LabelResolver | None = None,
) -> BatchReport:
    """Execute the full CSV-to-Nanopublications pipeline and return a structured ``BatchReport``."""
    if mode == PublishMode.PUBLISH and not confirm_live_publish:
        raise PublishSafetyError(
            "Refusing to publish to the live Nanopub network without confirm_live_publish=True (--confirm-live)."
        )

    if auth is None:
        auth = load_credentials(
            credentials_path,
            allow_placeholder=(mode == PublishMode.DRY_RUN),
        )

    config = load_config(config_path)
    active_validator: RowValidator = validator or StructuralValidator()
    active_resolver: LabelResolver | None = None
    if resolve_labels:
        active_resolver = label_resolver or OlsLabelResolver(cache_path=label_cache_path)
    out_dir = Path(output_dir) if output_dir is not None else None
    explicit_manifest = Path(manifest_path) if manifest_path is not None else None

    headers, row_iter = read_csv(csv_path, id_column=config.id_column, delimiter=delimiter)
    header_issues = active_validator.validate_headers(headers, config)

    manifest_targets = _resolve_manifest_targets(out_dir, explicit_manifest)
    published_hashes: set[str] = set()
    published_ids: set[str] = set()
    if mode == PublishMode.PUBLISH and not force_republish:
        for target in manifest_targets:
            h_set, id_set = _load_published_keys(target, use_id_column=config.id_column is not None)
            published_hashes.update(h_set)
            published_ids.update(id_set)

    report = BatchReport(
        template_name=config.name,
        mode=mode,
        can_sign=auth.can_sign,
        signer_orcid=auth.orcid_uri,
        header_issues=header_issues,
        manifest_paths=[str(t) for t in manifest_targets],
    )

    if report.has_header_errors:
        return report

    first_write_pending = {
        target: not (mode == PublishMode.PUBLISH and target.is_file())
        for target in manifest_targets
    }

    for row in row_iter:
        if limit is not None and report.processed_rows >= limit:
            break

        report.total_rows += 1
        validation = active_validator.validate_row(row, config)
        row_hash = compute_row_hash(validation.values, config)

        if not validation.is_valid:
            error_msgs = "; ".join(
                issue.message for issue in validation.issues if issue.level == "ERROR"
            )
            result = RowResult(
                row_number=row.row_number,
                row_id=row.row_id,
                row_hash=row_hash,
                status="validation_error",
                error=error_msgs,
                issues=validation.issues,
            )
            report.failed_rows += 1
            report.processed_rows += 1
            report.results.append(result)
            for target in manifest_targets:
                _persist_manifest_step(target, result, is_new_file=first_write_pending[target])
                first_write_pending[target] = False
            continue

        already_done = (row_hash in published_hashes) or (
            config.id_column is not None and row.row_id in published_ids
        )
        if mode == PublishMode.PUBLISH and not force_republish and already_done:
            result = RowResult(
                row_number=row.row_number,
                row_id=row.row_id,
                row_hash=row_hash,
                status="skipped_already_published",
                issues=validation.issues,
            )
            report.skipped_rows += 1
            report.processed_rows += 1
            report.results.append(result)
            continue

        resolved_iri_labels: dict[str, str] = {}
        row_issues = list(validation.issues)
        if active_resolver is not None:
            resolved_iri_labels, label_issues = resolve_row_labels(
                validation.values,
                config,
                active_resolver,
                row_number=row.row_number,
                row_id=row.row_id,
                strict=strict_labels,
            )
            row_issues.extend(label_issues)
            if any(issue.level == "ERROR" for issue in label_issues):
                error_msgs = "; ".join(
                    issue.message for issue in row_issues if issue.level == "ERROR"
                )
                result = RowResult(
                    row_number=row.row_number,
                    row_id=row.row_id,
                    row_hash=row_hash,
                    status="validation_error",
                    error=error_msgs,
                    issues=row_issues,
                )
                report.failed_rows += 1
                report.processed_rows += 1
                report.results.append(result)
                for target in manifest_targets:
                    _persist_manifest_step(target, result, is_new_file=first_write_pending[target])
                    first_write_pending[target] = False
                continue

        trig_path: Path | None = None
        if out_dir is not None:
            safe_id = _safe_filename_part(row.row_id)
            trig_path = out_dir / f"row_{row.row_number:04d}_{safe_id}.trig"

        try:
            np = build_nanopub(
                validation.values,
                config,
                auth,
                use_test_server=(mode != PublishMode.PUBLISH),
                resolved_labels=resolved_iri_labels,
            )
            outcome = process_nanopub(
                np,
                auth=auth,
                mode=mode,
                output_trig_path=trig_path,
                confirm_live_publish=confirm_live_publish,
            )
            if mode == PublishMode.DRY_RUN:
                status: RowStatus = "exported_signed" if outcome.signed else "exported_unsigned"
            elif mode == PublishMode.TEST:
                status = "published_test"
            else:
                status = "published_live"

            result = RowResult(
                row_number=row.row_number,
                row_id=row.row_id,
                row_hash=row_hash,
                status=status,
                nanopub_uri=outcome.nanopub_uri,
                trig_path=outcome.trig_path,
                issues=row_issues,
            )
            report.succeeded_rows += 1
        except Exception as exc:
            result = RowResult(
                row_number=row.row_number,
                row_id=row.row_id,
                row_hash=row_hash,
                status="publish_error",
                error=str(exc),
                issues=row_issues,
            )
            report.failed_rows += 1

        report.processed_rows += 1
        report.results.append(result)
        for target in manifest_targets:
            _persist_manifest_step(target, result, is_new_file=first_write_pending[target])
            first_write_pending[target] = False

        if mode in (PublishMode.TEST, PublishMode.PUBLISH) and rate_limit_seconds > 0:
            time.sleep(rate_limit_seconds)

    return report
