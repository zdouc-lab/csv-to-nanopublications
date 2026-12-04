"""Tests for EMBL-EBI OLS4 ontology label resolution, caching, and pipeline integration."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import requests

from csv_to_nanopublications.config import load_config
from csv_to_nanopublications.labels import (
    LabelLookupError,
    OlsLabelResolver,
    double_encode_iri,
    get_envo_term,
    infer_ontology_from_iri,
    resolve_row_labels,
)
from csv_to_nanopublications.pipeline import run_pipeline
from csv_to_nanopublications.publisher import PublishMode

REPO_ROOT = Path(__file__).resolve().parents[1]


class _MockResponse:
    def __init__(
        self,
        status_code: int,
        payload: Any = None,
        *,
        json_error: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400

    def json(self) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._payload


class _FakeSession:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[str] = []

    def get(self, url: str, **kwargs: Any) -> _MockResponse:
        self.calls.append(url)
        return self._handler(url, kwargs)


def test_double_encode_iri_and_ontology_inference() -> None:
    iri = "http://purl.obolibrary.org/obo/ENVO_01000246"
    assert (
        double_encode_iri(iri)
        == "http%253A%252F%252Fpurl.obolibrary.org%252Fobo%252FENVO_01000246"
    )

    assert infer_ontology_from_iri("http://purl.obolibrary.org/obo/ENVO_01000246") == "envo"
    assert infer_ontology_from_iri("https://purl.obolibrary.org/obo/BTO_0000142") == "bto"
    assert infer_ontology_from_iri("http://purl.obolibrary.org/obo/CHEBI_15377") == "chebi"
    assert infer_ontology_from_iri("http://id.nlm.nih.gov/mesh/D044822") == "mesh"
    assert infer_ontology_from_iri("https://id.nlm.nih.gov/mesh/D044822") == "mesh"
    assert infer_ontology_from_iri("http://www.ebi.ac.uk/efo/EFO_0000400") == "efo"

    # Non-ontology URLs must not be inferred as OLS terms
    assert infer_ontology_from_iri("https://orcid.org/0000-0001-6534-6609") is None
    assert infer_ontology_from_iri("https://github.com/nps4nps/protocols/blob/0.1.1/p.md") is None
    assert infer_ontology_from_iri("https://www.inaturalist.org/observations/293778918") is None
    assert infer_ontology_from_iri("https://www.checklistbank.org/dataset/9880/taxon/6RGF") is None


def test_ols_resolver_in_memory_and_json_file_cache(tmp_path: Path) -> None:
    iri = "http://purl.obolibrary.org/obo/ENVO_01000246"
    cache_file = tmp_path / "ols_cache.json"

    def handler(url: str, kwargs: dict[str, Any]) -> _MockResponse:
        assert kwargs["timeout"] == 5.0
        assert "/ontologies/envo/terms/" in url
        return _MockResponse(
            200,
            {
                "iri": iri,
                "label": "village biome",
                "obo_id": "ENVO:01000246",
                "ontology_name": "envo",
                "description": ["An anthropogenic terrestrial biome."],
            },
        )

    session = _FakeSession(handler)
    resolver = OlsLabelResolver(
        timeout_seconds=5.0,
        min_interval_seconds=0.0,
        cache_path=cache_file,
        session=session,  # type: ignore[arg-type]
    )

    assert resolver.lookup_label(iri) == "village biome"
    # Second lookup hits in-memory cache with no extra HTTP call
    assert resolver.lookup_label(iri) == "village biome"
    assert len(session.calls) == 1
    assert cache_file.is_file()

    # A new resolver with an always-failing session resolves from the persisted JSON cache
    def fail_handler(url: str, kwargs: dict[str, Any]) -> _MockResponse:
        raise AssertionError("Should have resolved from disk cache without HTTP calls")

    offline_session = _FakeSession(fail_handler)
    cached_resolver = OlsLabelResolver(
        min_interval_seconds=0.0,
        cache_path=cache_file,
        session=offline_session,  # type: ignore[arg-type]
    )
    term = cached_resolver.lookup_term(iri)
    assert term.label == "village biome"
    assert term.obo_id == "ENVO:01000246"
    assert offline_session.calls == []


def test_ols_resolver_accepts_simple_string_json_cache(tmp_path: Path) -> None:
    cache_file = tmp_path / "simple_cache.json"
    cache_file.write_text(
        json.dumps({"http://id.nlm.nih.gov/mesh/D044822": "Biodiversity"}),
        encoding="utf-8",
    )

    resolver = OlsLabelResolver(cache_path=cache_file, min_interval_seconds=0.0)
    assert resolver.lookup_label("http://id.nlm.nih.gov/mesh/D044822") == "Biodiversity"


def test_ols_resolver_fallback_and_error_handling() -> None:
    unknown_iri = "http://example.org/ontology/Term123"

    def fallback_handler(url: str, kwargs: dict[str, Any]) -> _MockResponse:
        if "/terms?iri=" in url:
            return _MockResponse(
                200,
                {
                    "_embedded": {
                        "terms": [
                            {"label": "Secondary copy", "is_defining_ontology": False},
                            {
                                "label": "Primary Term",
                                "is_defining_ontology": True,
                                "ontology_name": "custom",
                            },
                        ]
                    }
                },
            )
        return _MockResponse(404)

    session = _FakeSession(fallback_handler)
    resolver = OlsLabelResolver(min_interval_seconds=0.0, session=session)  # type: ignore[arg-type]
    assert resolver.lookup_label(unknown_iri) == "Primary Term"

    # Error cases: timeout, malformed JSON, missing label, and negative caching
    def failing_handler(url: str, kwargs: dict[str, Any]) -> _MockResponse:
        if "timeout" in url:
            raise requests.Timeout("timed out")
        if "badjson" in url:
            return _MockResponse(200, json_error=ValueError("bad json"))
        if "empty" in url:
            return _MockResponse(200, {"label": ""})
        return _MockResponse(404)

    bad_session = _FakeSession(failing_handler)
    bad_resolver = OlsLabelResolver(min_interval_seconds=0.0, session=bad_session)  # type: ignore[arg-type]

    with pytest.raises(LabelLookupError, match="timed out"):
        bad_resolver.lookup_label("http://example.org/timeout")
    # Negative cache prevents repeating failed network lookups
    with pytest.raises(LabelLookupError, match="timed out"):
        bad_resolver.lookup_label("http://example.org/timeout")
    assert len(bad_session.calls) == 1

    with pytest.raises(LabelLookupError, match="Invalid JSON"):
        bad_resolver.lookup_label("http://example.org/badjson")

    with pytest.raises(LabelLookupError, match="no label"):
        bad_resolver.lookup_label("http://example.org/empty", ontology="envo")

    with pytest.raises(LabelLookupError, match="not found"):
        bad_resolver.lookup_label("http://example.org/missing", ontology="envo")


def test_get_envo_term_uses_conftest_mock() -> None:
    assert get_envo_term("http://purl.obolibrary.org/obo/ENVO_01000246") == "village biome"


def test_resolve_row_labels_graceful_degradation_and_strict_mode(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "declareCollectionSample.yaml")
    row = {
        "DateTimeXSD": "2026-09-24T12:00:00",
        "hasSamplingPurpose": "http://id.nlm.nih.gov/mesh/D044822",
        "hasProtocol": "https://example.org/p.md",
        "contactPerson": "https://orcid.org/0000-0001-6534-6609",
        "sampleMaterial": "http://purl.obolibrary.org/obo/ENVO_00002263",
        "sampleLocationX": "46.857222",
        "sampleLocationY": "12.860833",
        "locationEcosystem": "http://purl.obolibrary.org/obo/ENVO_01000246",
        "collector": "https://orcid.org/0000-0001-6534-6609",
    }
    original_snapshot = dict(row)

    def partial_handler(url: str, kwargs: dict[str, Any]) -> _MockResponse:
        if "ENVO_01000246" in url:
            return _MockResponse(503)
        if "ENVO_00002263" in url:
            return _MockResponse(200, {"label": "garden soil"})
        if "D044822" in url:
            return _MockResponse(200, {"label": "Biodiversity"})
        return _MockResponse(404)

    partial_resolver = OlsLabelResolver(
        min_interval_seconds=0.0,
        session=_FakeSession(partial_handler),  # type: ignore[arg-type]
    )

    resolved, warnings = resolve_row_labels(row, cfg, partial_resolver, row_number=2, row_id="line-2")
    assert row == original_snapshot
    assert resolved == {
        "http://id.nlm.nih.gov/mesh/D044822": "Biodiversity",
        "http://purl.obolibrary.org/obo/ENVO_00002263": "garden soil",
    }
    assert len(warnings) == 1
    assert warnings[0].level == "WARNING"
    assert "ENVO_01000246" in warnings[0].message

    # Strict mode turns failed lookup into ERROR and fails the row in run_pipeline
    csv_file = tmp_path / "sample.csv"
    csv_file.write_text((REPO_ROOT / "exampleSample.csv").read_text(encoding="utf-8"), encoding="utf-8")

    strict_report = run_pipeline(
        REPO_ROOT / "declareCollectionSample.yaml",
        csv_file,
        credentials_path=REPO_ROOT / "nanodashCredentials.json",
        mode=PublishMode.DRY_RUN,
        strict_labels=True,
        label_resolver=partial_resolver,
    )
    assert strict_report.failed_rows == 1
    assert strict_report.results[0].status == "validation_error"
    assert "ENVO_01000246" in (strict_report.results[0].error or "")


def test_yaml_label_ols_spec_opt_in_and_opt_out(tmp_path: Path) -> None:
    yaml_text = """
name: "OLS Spec Override Test"
templates:
  assertion: "https://example.org/tpl/assertion"
  provenance: "https://example.org/tpl/prov"
  pubinfo: []
license: "https://creativecommons.org/licenses/by/4.0/"
prefixes:
  rdf: "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  rdfs: "http://www.w3.org/2000/01/rdf-schema#"
  prov: "http://www.w3.org/ns/prov#"
columns:
  - name: "ignoredOntology"
    type: text
    required: true
  - name: "explicitTerm"
    type: text
    required: true
  - name: "collector"
    type: text
    required: true
nodes:
  - sample
assertion:
  - subject: sample
    predicate: "https://example.org/ignored"
    object: {column: "ignoredOntology", as: iri}
    label: {ols: false}
  - subject: sample
    predicate: "https://example.org/explicit"
    object: {column: "explicitTerm", as: iri}
    label: {ols: "customont"}
provenance:
  - subject: "@assertion"
    predicate: prov:wasAttributedTo
    object: {column: "collector", as: iri}
"""
    cfg_path = tmp_path / "ols_spec.yaml"
    cfg_path.write_text(yaml_text, encoding="utf-8")
    cfg = load_config(cfg_path)

    seen_urls: list[str] = []

    def handler(url: str, kwargs: dict[str, Any]) -> _MockResponse:
        seen_urls.append(url)
        return _MockResponse(200, {"label": "Explicit Custom Label", "ontology_name": "customont"})

    resolver = OlsLabelResolver(min_interval_seconds=0.0, session=_FakeSession(handler))  # type: ignore[arg-type]
    resolved, issues = resolve_row_labels(
        {
            "ignoredOntology": "http://purl.obolibrary.org/obo/ENVO_01000246",
            "explicitTerm": "https://example.org/terms/T1",
            "collector": "https://orcid.org/0000-0001-6534-6609",
        },
        cfg,
        resolver,
    )
    assert issues == []
    assert resolved == {"https://example.org/terms/T1": "Explicit Custom Label"}
    assert len(seen_urls) == 1
    assert "/ontologies/customont/terms/" in seen_urls[0]
