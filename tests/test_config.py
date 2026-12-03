"""Tests for YAML template config loading and cross-reference validation."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from csv_to_nanopublications.config import ConfigError, expand_iri, load_config

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_load_declare_collection_sample_config() -> None:
    cfg = load_config(REPO_ROOT / "declareCollectionSample.yaml")
    assert cfg.name == "Declaring the collection of a sample"
    assert cfg.id_column is None
    assert "bio" in cfg.prefixes
    assert len(cfg.columns) == 19
    assert len(cfg.derived) == 1
    assert cfg.derived[0].name == "locationCoordinates"
    assert len(cfg.assertion) == 19
    assert len(cfg.provenance) == 1
    assert cfg.pubinfo.introduces == "sample"


def test_undeclared_prefix_raises_config_error(tmp_path: Path) -> None:
    raw = yaml.safe_load((REPO_ROOT / "declareCollectionSample.yaml").read_text(encoding="utf-8"))
    del raw["prefixes"]["bio"]
    bad_yaml = tmp_path / "missing_bio.yaml"
    bad_yaml.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(ConfigError, match="Unknown prefix 'bio'"):
        load_config(bad_yaml)


def test_undeclared_node_raises_config_error(tmp_path: Path) -> None:
    raw = yaml.safe_load((REPO_ROOT / "declareCollectionSample.yaml").read_text(encoding="utf-8"))
    raw["nodes"] = ["sample", "sampleLocation"]  # omit sampleMaterial
    bad_yaml = tmp_path / "missing_node.yaml"
    bad_yaml.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(ConfigError, match="sampleMaterial"):
        load_config(bad_yaml)


def test_unknown_column_in_assertion_raises_config_error(tmp_path: Path) -> None:
    raw = yaml.safe_load((REPO_ROOT / "declareCollectionSample.yaml").read_text(encoding="utf-8"))
    raw["assertion"][1]["object"]["column"] = "nonExistentCol"
    bad_yaml = tmp_path / "missing_col.yaml"
    bad_yaml.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(ConfigError, match="nonExistentCol"):
        load_config(bad_yaml)


def test_expand_iri() -> None:
    prefixes = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#"}
    assert str(expand_iri("rdf:type", prefixes)) == "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    assert str(expand_iri("https://schema.org/about", prefixes)) == "https://schema.org/about"
    with pytest.raises(ConfigError, match="Unknown prefix"):
        expand_iri("bio:Sample", prefixes)
