"""Tests for the thin CLI wrapper."""

from __future__ import annotations

from pathlib import Path

from csv_to_nanopublications.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_cli_dry_run_default_succeeds(tmp_path: Path) -> None:
    out_dir = tmp_path / "cli_out"
    code = main(
        [
            str(REPO_ROOT / "declareCollectionSample.yaml"),
            str(REPO_ROOT / "exampleSample.csv"),
            "--credentials",
            str(REPO_ROOT / "nanodashCredentials.json"),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert code == 0
    assert (out_dir / "row_0002_line-2.trig").is_file()
    assert (out_dir / "batch_manifest.jsonl").is_file()


def test_cli_refuses_live_publish_without_confirm_flag(tmp_path: Path) -> None:
    code = main(
        [
            str(REPO_ROOT / "declareCollectionSample.yaml"),
            str(REPO_ROOT / "exampleSample.csv"),
            "--mode",
            "publish",
            "--output-dir",
            str(tmp_path / "should_not_run"),
        ]
    )
    assert code == 2


def test_cli_rejects_placeholder_creds_in_test_mode(tmp_path: Path) -> None:
    code = main(
        [
            str(REPO_ROOT / "declareCollectionSample.yaml"),
            str(REPO_ROOT / "exampleSample.csv"),
            "--credentials",
            str(REPO_ROOT / "nanodashCredentials.json"),
            "--mode",
            "test",
            "--output-dir",
            str(tmp_path / "should_not_run"),
        ]
    )
    assert code == 1
