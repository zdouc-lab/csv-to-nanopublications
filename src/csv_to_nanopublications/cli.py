"""Thin CLI entrypoint wrapping the csv-to-nanopublications library pipeline."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from csv_to_nanopublications.auth import CredentialsError
from csv_to_nanopublications.config import ConfigError
from csv_to_nanopublications.labels import LabelLookupError
from csv_to_nanopublications.pipeline import BatchReport, run_pipeline
from csv_to_nanopublications.publisher import PublishMode, PublishSafetyError
from csv_to_nanopublications.reader import CSVReadError


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="csv-to-nanopubs",
        description="Convert CSV rows into Nanopublications using a YAML template config.",
    )
    parser.add_argument("config", type=Path, help="Path to the template YAML config file.")
    parser.add_argument("csv", type=Path, help="Path to the input CSV file.")
    parser.add_argument(
        "-c",
        "--credentials",
        type=Path,
        default=None,
        help="Path to credentials JSON (optional in dry-run; required in test/publish).",
    )
    parser.add_argument(
        "-m",
        "--mode",
        type=PublishMode,
        choices=list(PublishMode),
        default=PublishMode.DRY_RUN,
        help="Execution mode: dry-run (default, local TriG only), test (test server), or publish (live network).",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for exported .trig files and default manifests (defaults to ./output in dry-run).",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Explicit manifest path (.jsonl or .csv) for tracking and resuming batches.",
    )
    parser.add_argument(
        "--limit",
        type=_positive_int,
        default=None,
        help="Maximum number of non-empty CSV rows to process.",
    )
    parser.add_argument(
        "--delimiter",
        default=None,
        help="Override auto-detected CSV delimiter (e.g. ',', ';', or 'tab').",
    )
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="Required explicit confirmation flag when using --mode publish.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reprocess rows even if recorded as published_live in the manifest.",
    )
    parser.add_argument(
        "--resolve-labels",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Resolve human-readable ontology labels via EMBL-EBI OLS4 (use --no-resolve-labels for offline runs).",
    )
    parser.add_argument(
        "--label-cache",
        type=Path,
        default=None,
        help="Optional JSON file path to cache resolved OLS4 labels across runs.",
    )
    parser.add_argument(
        "--strict-labels",
        action="store_true",
        help="Fail a row with validation_error if an OLS4 label lookup fails instead of warning.",
    )
    return parser


def _print_report(report: BatchReport) -> None:
    print(f"Template: {report.template_name}")
    print(f"Mode:     {report.mode.value}")
    if report.can_sign:
        print(f"Signer:   {report.signer_orcid}")
    else:
        print(f"Signer:   unsigned placeholder ({report.signer_orcid})")

    for issue in report.header_issues:
        print(f"[{issue.level}] header: {issue.message}")

    for item in report.results:
        for issue in item.issues:
            print(f"[{issue.level}] line {item.row_number} ({item.row_id}): {issue.message}")
        detail = item.nanopub_uri or item.trig_path or item.error or "-"
        print(f"  line {item.row_number} ({item.row_id}): {item.status} -> {detail}")

    print(
        f"Summary: total={report.total_rows} succeeded={report.succeeded_rows} "
        f"skipped={report.skipped_rows} failed={report.failed_rows}"
    )
    if report.manifest_paths:
        print(f"Manifests: {', '.join(report.manifest_paths)}")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint exposed as ``csv-to-nanopubs``."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    output_dir = args.output_dir
    if output_dir is None and args.manifest is None and args.mode == PublishMode.DRY_RUN:
        output_dir = Path("output")

    try:
        report = run_pipeline(
            args.config,
            args.csv,
            credentials_path=args.credentials,
            mode=args.mode,
            output_dir=output_dir,
            manifest_path=args.manifest,
            limit=args.limit,
            delimiter=args.delimiter,
            confirm_live_publish=args.confirm_live,
            force_republish=args.force,
            rate_limit_seconds=0.5 if args.mode != PublishMode.DRY_RUN else 0.0,
            resolve_labels=args.resolve_labels,
            label_cache_path=args.label_cache,
            strict_labels=args.strict_labels,
        )
    except PublishSafetyError as exc:
        print(f"SAFETY STOP: {exc}", file=sys.stderr)
        return 2
    except (CredentialsError, ConfigError, CSVReadError, LabelLookupError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    _print_report(report)
    if report.has_header_errors or report.failed_rows > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
