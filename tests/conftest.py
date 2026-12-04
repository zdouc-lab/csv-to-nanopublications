"""Global pytest fixtures ensuring tests never perform live HTTP calls."""

from __future__ import annotations

from typing import Any

import pytest
import requests

from csv_to_nanopublications.labels import double_encode_iri

MOCK_OLS4_RESPONSES: dict[str, dict[str, Any]] = {
    (
        "https://www.ebi.ac.uk/ols4/api/ontologies/envo/terms/"
        + double_encode_iri("http://purl.obolibrary.org/obo/ENVO_01000246")
    ): {
        "iri": "http://purl.obolibrary.org/obo/ENVO_01000246",
        "label": "village biome",
        "obo_id": "ENVO:01000246",
        "ontology_name": "envo",
        "description": ["A village biome is an anthropogenic terrestrial biome."],
    },
    (
        "https://www.ebi.ac.uk/ols4/api/ontologies/envo/terms/"
        + double_encode_iri("http://purl.obolibrary.org/obo/ENVO_00002263")
    ): {
        "iri": "http://purl.obolibrary.org/obo/ENVO_00002263",
        "label": "garden soil",
        "obo_id": "ENVO:00002263",
        "ontology_name": "envo",
        "description": ["A portion of soil which is found in a garden."],
    },
    (
        "https://www.ebi.ac.uk/ols4/api/ontologies/mesh/terms/"
        + double_encode_iri("http://id.nlm.nih.gov/mesh/D044822")
    ): {
        "iri": "http://id.nlm.nih.gov/mesh/D044822",
        "label": "Biodiversity",
        "obo_id": "mesh:D044822",
        "ontology_name": "mesh",
        "description": ["The variety of all native living organisms."],
    },
}


class _FakeResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400

    def json(self) -> Any:
        return self._payload


@pytest.fixture(autouse=True)
def block_live_ols_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Intercept ``requests.Session.get`` so tests remain hermetic and offline."""

    def _fake_get(self: requests.Session, url: str, **kwargs: Any) -> _FakeResponse:
        if url in MOCK_OLS4_RESPONSES:
            return _FakeResponse(200, MOCK_OLS4_RESPONSES[url])
        raise AssertionError(f"Unexpected unmocked HTTP GET in test suite: {url}")

    monkeypatch.setattr(requests.Session, "get", _fake_get)
