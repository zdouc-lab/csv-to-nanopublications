"""Tests for structural CSV validation, coordinate derivation, and custom rule hooks."""

from __future__ import annotations

from pathlib import Path

from csv_to_nanopublications.config import ColumnSpec, load_config
from csv_to_nanopublications.reader import CSVRow, read_csv
from csv_to_nanopublications.validator import StructuralValidator

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_example_sample_passes_structural_validation() -> None:
    cfg = load_config(REPO_ROOT / "declareCollectionSample.yaml")
    headers, rows_iter = read_csv(REPO_ROOT / "exampleSample.csv", id_column=cfg.id_column)
    validator = StructuralValidator()

    assert validator.validate_headers(headers, cfg) == []
    result = validator.validate_row(next(rows_iter), cfg)
    assert result.is_valid is True
    assert result.issues == []
    assert result.values["locationCoordinates"] == "+46.857222+12.860833+1200"


def test_coordinate_normalization_and_bounds() -> None:
    cfg = load_config(REPO_ROOT / "declareCollectionSample.yaml")
    validator = StructuralValidator()

    good_row = CSVRow(
        row_number=2,
        row_id="line-2",
        values={
            "DateTimeXSD": "2026-09-24T12:00:00",
            "hasSamplingPurpose": "http://id.nlm.nih.gov/mesh/D044822",
            "hasProtocol": "https://example.org/p.md",
            "contactPerson": "https://orcid.org/0000-0001-6534-6609",
            "sampleMaterial": "http://purl.obolibrary.org/obo/ENVO_00002263",
            "sampleLocationX": "-3,5",
            "sampleLocationY": "12,25",
            "sampleLocationZ": "",
            "locationEcosystem": "http://purl.obolibrary.org/obo/ENVO_01000246",
            "collector": "https://orcid.org/0000-0001-6534-6609",
        },
    )
    res_good = validator.validate_row(good_row, cfg)
    assert res_good.is_valid is True
    assert res_good.values["locationCoordinates"] == "-3.5+12.25"

    bad_row = CSVRow(
        row_number=3,
        row_id="line-3",
        values={**good_row.values, "sampleLocationX": "95.0", "hasProtocol": "not a url"},
    )
    res_bad = validator.validate_row(bad_row, cfg)
    assert res_bad.is_valid is False
    msgs = [i.message for i in res_bad.issues if i.level == "ERROR"]
    assert any("latitude" in m for m in msgs)
    assert any("hasProtocol" in m for m in msgs)


def test_custom_column_validator_hook() -> None:
    cfg = load_config(REPO_ROOT / "declareCollectionSample.yaml")
    _, rows_iter = read_csv(REPO_ROOT / "exampleSample.csv", id_column=cfg.id_column)
    row = next(rows_iter)

    def require_https_mesh(val: str, col: ColumnSpec) -> tuple[str, str | None]:
        if val.startswith("http://"):
            return val.replace("http://", "https://", 1), None
        return val, f"unexpected value for {col.name}"

    validator = StructuralValidator(column_validators={"mesh_id": require_https_mesh})
    res = validator.validate_row(row, cfg)
    assert res.is_valid is True
    assert res.values["hasSamplingPurpose"] == "https://id.nlm.nih.gov/mesh/D044822"
