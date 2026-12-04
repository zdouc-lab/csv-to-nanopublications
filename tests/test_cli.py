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


def test_cli_no_resolve_labels_and_label_cache(tmp_path: Path) -> None:
    out_no_labels = tmp_path / "cli_no_labels"
    code_no_labels = main(
        [
            str(REPO_ROOT / "declareCollectionSample.yaml"),
            str(REPO_ROOT / "exampleSample.csv"),
            "--credentials",
            str(REPO_ROOT / "nanodashCredentials.json"),
            "--no-resolve-labels",
            "--output-dir",
            str(out_no_labels),
        ]
    )
    assert code_no_labels == 0
    trig_no_labels = (out_no_labels / "row_0002_line-2.trig").read_text(encoding="utf-8")
    assert "Sampling from http://purl.obolibrary.org/obo/ENVO_01000246" in trig_no_labels
    assert "hasLabelFromApi" not in trig_no_labels

    out_with_cache = tmp_path / "cli_with_cache"
    cache_file = tmp_path / "cache.json"
    code_cached = main(
        [
            str(REPO_ROOT / "declareCollectionSample.yaml"),
            str(REPO_ROOT / "exampleSample.csv"),
            "--credentials",
            str(REPO_ROOT / "nanodashCredentials.json"),
            "--label-cache",
            str(cache_file),
            "--output-dir",
            str(out_with_cache),
        ]
    )
    assert code_cached == 0
    assert cache_file.is_file()
    trig_with_labels = (out_with_cache / "row_0002_line-2.trig").read_text(encoding="utf-8")
    assert "Sampling from village biome" in trig_with_labels
    assert "hasLabelFromApi" in trig_with_labels


def test_cli_rejects_corrupt_label_cache(tmp_path: Path) -> None:
    bad_cache = tmp_path / "bad_cache.json"
    bad_cache.write_text("{not valid json", encoding="utf-8")
    code = main(
        [
            str(REPO_ROOT / "declareCollectionSample.yaml"),
            str(REPO_ROOT / "exampleSample.csv"),
            "--label-cache",
            str(bad_cache),
            "--output-dir",
            str(tmp_path / "should_not_run"),
        ]
    )
    assert code == 1
