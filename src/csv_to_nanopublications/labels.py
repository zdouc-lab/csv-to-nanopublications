"""EMBL-EBI OLS4 ontology label resolution, caching, and row enrichment."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import requests
from pydantic import BaseModel, ConfigDict, ValidationError

from csv_to_nanopublications.config import (
    ColumnTermSpec,
    ConfigError,
    IriRefSpec,
    LabelColumnSpec,
    LabelMapSpec,
    LabelOlsSpec,
    TemplateConfig,
    expand_iri,
)
from csv_to_nanopublications.validator import ValidationIssue

DEFAULT_OLS4_BASE_URL = "https://www.ebi.ac.uk/ols4/api"

DEFAULT_IRI_PREFIX_ONTOLOGIES: dict[str, str] = {
    "http://id.nlm.nih.gov/mesh/": "mesh",
    "https://id.nlm.nih.gov/mesh/": "mesh",
    "http://www.ebi.ac.uk/efo/EFO_": "efo",
    "https://www.ebi.ac.uk/efo/EFO_": "efo",
    "http://edamontology.org/": "edam",
    "https://edamontology.org/": "edam",
    "http://semanticscience.org/resource/SIO_": "sio",
}

_OBO_PURL_RE = re.compile(
    r"^https?://purl\.obolibrary\.org/obo/([A-Za-z][A-Za-z0-9]*)_[A-Za-z0-9._-]+$"
)
_PLACEHOLDER_RE = re.compile(r"\{([^{}]+)\}")
_URI_SCHEMES = ("http://", "https://", "urn:")


class LabelLookupError(RuntimeError):
    """Raised when an OLS4 term lookup or label cache load fails."""


class OntologyTerm(BaseModel):
    """Cached OLS4 term metadata for an ontology IRI."""

    model_config = ConfigDict(frozen=True)

    iri: str
    label: str
    ontology: str | None = None
    obo_id: str | None = None
    description: str | None = None


class LabelResolver(Protocol):
    """Protocol for ontology IRI-to-label resolvers."""

    def lookup_label(self, iri: str, *, ontology: str | None = None) -> str:
        """Resolve a human-readable label for ``iri``."""


def double_encode_iri(iri: str) -> str:
    """Double URL-encode an IRI as required by OLS4 ``/terms/{iri}`` endpoints."""
    return quote(quote(iri.strip(), safe=""), safe="")


def infer_ontology_from_iri(
    iri: str,
    iri_prefix_map: Mapping[str, str] | None = None,
) -> str | None:
    """Infer an OLS4 ontology slug from an ontology IRI, or return ``None`` if unrecognized."""
    cleaned = iri.strip()
    if not cleaned:
        return None

    prefix_map = (
        {**DEFAULT_IRI_PREFIX_ONTOLOGIES, **iri_prefix_map}
        if iri_prefix_map
        else DEFAULT_IRI_PREFIX_ONTOLOGIES
    )
    for prefix, ont_slug in prefix_map.items():
        if cleaned.startswith(prefix):
            return ont_slug.strip().lower()

    obo_match = _OBO_PURL_RE.match(cleaned)
    if obo_match:
        return obo_match.group(1).lower()

    return None


def _extract_label(term_data: Mapping[str, Any]) -> str:
    raw_label = term_data.get("label")
    if isinstance(raw_label, str):
        return raw_label.strip()
    if isinstance(raw_label, list):
        for item in raw_label:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return ""


def _extract_description(term_data: Mapping[str, Any]) -> str | None:
    raw_desc = term_data.get("description")
    if isinstance(raw_desc, list):
        for item in raw_desc:
            if isinstance(item, str) and item.strip():
                return item.strip()
    elif isinstance(raw_desc, str) and raw_desc.strip():
        return raw_desc.strip()
    return None


class OlsLabelResolver:
    """EMBL-EBI OLS4 term label client with in-memory and optional JSON file caching."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_OLS4_BASE_URL,
        timeout_seconds: float = 10.0,
        min_interval_seconds: float = 0.2,
        cache_path: Path | str | None = None,
        iri_prefix_map: Mapping[str, str] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._min_interval_seconds = max(0.0, min_interval_seconds)
        self._cache_path = Path(cache_path) if cache_path is not None else None
        self._iri_prefix_map = dict(iri_prefix_map or {})
        self._session = session if session is not None else requests.Session()
        self._cache: dict[str, OntologyTerm] = {}
        self._failed_cache: dict[tuple[str, str | None], str] = {}
        self._last_request_at: float | None = None

        if self._cache_path is not None and self._cache_path.is_file():
            self._load_cache_file(self._cache_path)

    @property
    def cache(self) -> dict[str, OntologyTerm]:
        """Return a shallow copy of cached ontology terms."""
        return dict(self._cache)

    def _load_cache_file(self, path: Path) -> None:
        try:
            raw_text = path.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
        except (OSError, json.JSONDecodeError) as exc:
            raise LabelLookupError(f"Could not read OLS label cache '{path}': {exc}") from exc

        if not isinstance(payload, dict):
            raise LabelLookupError(f"OLS label cache '{path}' must be a JSON object.")

        for iri, entry in payload.items():
            if not isinstance(iri, str) or not iri.strip():
                raise LabelLookupError(f"Invalid IRI key in OLS label cache '{path}': {iri!r}")
            cleaned_iri = iri.strip()
            if isinstance(entry, str):
                label = entry.strip()
                if not label:
                    raise LabelLookupError(
                        f"Empty cached label string for '{cleaned_iri}' in '{path}'."
                    )
                self._cache[cleaned_iri] = OntologyTerm(iri=cleaned_iri, label=label)
            elif isinstance(entry, dict):
                try:
                    term = OntologyTerm.model_validate({"iri": cleaned_iri, **entry})
                except ValidationError as exc:
                    raise LabelLookupError(
                        f"Invalid cached entry for '{cleaned_iri}' in '{path}': {exc}"
                    ) from exc
                if not term.label.strip():
                    raise LabelLookupError(
                        f"Empty cached label for '{cleaned_iri}' in '{path}'."
                    )
                self._cache[cleaned_iri] = term
            else:
                raise LabelLookupError(
                    f"Unsupported cache value for '{cleaned_iri}' in '{path}': {type(entry).__name__}"
                )

    def _save_cache_file(self) -> None:
        if self._cache_path is None:
            return
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        serializable = {iri: term.model_dump() for iri, term in sorted(self._cache.items())}
        self._cache_path.write_text(
            json.dumps(serializable, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def _respect_rate_limit(self) -> None:
        if self._min_interval_seconds <= 0 or self._last_request_at is None:
            return
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self._min_interval_seconds:
            time.sleep(self._min_interval_seconds - elapsed)

    def _get_json(self, url: str) -> tuple[int, dict[str, Any]]:
        self._respect_rate_limit()
        self._last_request_at = time.monotonic()
        try:
            response = self._session.get(
                url,
                headers={"Accept": "application/json"},
                timeout=self._timeout_seconds,
            )
        except requests.RequestException as exc:
            raise LabelLookupError(f"OLS4 request failed for '{url}': {exc}") from exc

        if response.status_code == 404:
            return 404, {}
        if not response.ok:
            raise LabelLookupError(f"OLS4 returned HTTP {response.status_code} for '{url}'.")

        try:
            data = response.json()
        except ValueError as exc:
            raise LabelLookupError(f"Invalid JSON returned by OLS4 for '{url}': {exc}") from exc

        if not isinstance(data, dict):
            raise LabelLookupError(f"Unexpected non-object JSON returned by OLS4 for '{url}'.")
        return response.status_code, data

    def _lookup_via_terms_endpoint(self, iri: str) -> OntologyTerm:
        url = f"{self._base_url}/terms?iri={quote(iri, safe='')}"
        status, data = self._get_json(url)
        if status == 404:
            raise LabelLookupError(f"Term '{iri}' was not found in OLS4.")

        embedded = data.get("_embedded")
        terms = embedded.get("terms") if isinstance(embedded, dict) else None
        if not isinstance(terms, list) or not terms:
            raise LabelLookupError(f"Term '{iri}' was not found in OLS4.")

        chosen: Mapping[str, Any] | None = None
        chosen_label = ""
        for entry in terms:
            if not isinstance(entry, Mapping):
                continue
            label = _extract_label(entry)
            if not label:
                continue
            if entry.get("is_defining_ontology") is True:
                chosen = entry
                chosen_label = label
                break
            if chosen is None:
                chosen = entry
                chosen_label = label

        if chosen is None or not chosen_label:
            raise LabelLookupError(f"OLS4 response for '{iri}' contained no non-empty label.")

        ont_name = chosen.get("ontology_name")
        obo_id = chosen.get("obo_id")
        return OntologyTerm(
            iri=iri,
            label=chosen_label,
            ontology=str(ont_name).strip().lower() if isinstance(ont_name, str) and ont_name.strip() else None,
            obo_id=str(obo_id).strip() if isinstance(obo_id, str) and obo_id.strip() else None,
            description=_extract_description(chosen),
        )

    def lookup_term(self, iri: str, *, ontology: str | None = None) -> OntologyTerm:
        """Look up full term metadata from cache or OLS4 for ``iri``."""
        cleaned = iri.strip()
        if not cleaned:
            raise LabelLookupError("Cannot look up OLS4 label for an empty IRI.")

        if cleaned in self._cache:
            return self._cache[cleaned]

        explicit_ont = ontology.strip().lower() if ontology else None
        err_key = (cleaned, explicit_ont)
        if err_key in self._failed_cache:
            raise LabelLookupError(self._failed_cache[err_key])

        inferred_ont = None if explicit_ont else infer_ontology_from_iri(cleaned, self._iri_prefix_map)
        active_ont = explicit_ont or inferred_ont

        try:
            if active_ont is not None:
                encoded = double_encode_iri(cleaned)
                url = f"{self._base_url}/ontologies/{active_ont}/terms/{encoded}"
                status, data = self._get_json(url)
                if status == 404:
                    if explicit_ont is None:
                        term = self._lookup_via_terms_endpoint(cleaned)
                    else:
                        raise LabelLookupError(
                            f"Term '{cleaned}' not found in OLS4 ontology '{active_ont}'."
                        )
                else:
                    label = _extract_label(data)
                    if not label:
                        raise LabelLookupError(
                            f"OLS4 term '{cleaned}' in ontology '{active_ont}' has no label."
                        )
                    ont_name = data.get("ontology_name")
                    obo_id = data.get("obo_id")
                    term = OntologyTerm(
                        iri=cleaned,
                        label=label,
                        ontology=(
                            str(ont_name).strip().lower()
                            if isinstance(ont_name, str) and ont_name.strip()
                            else active_ont
                        ),
                        obo_id=str(obo_id).strip() if isinstance(obo_id, str) and obo_id.strip() else None,
                        description=_extract_description(data),
                    )
            else:
                term = self._lookup_via_terms_endpoint(cleaned)
        except LabelLookupError as exc:
            self._failed_cache[err_key] = str(exc)
            raise

        self._cache[cleaned] = term
        self._save_cache_file()
        return term

    def lookup_label(self, iri: str, *, ontology: str | None = None) -> str:
        """Resolve and return the human-readable label for ``iri``."""
        return self.lookup_term(iri, ontology=ontology).label


def get_ols_label(
    iri: str,
    *,
    ontology: str | None = None,
    timeout_seconds: float = 10.0,
) -> str:
    """Convenience helper to fetch a single OLS4 term label."""
    resolver = OlsLabelResolver(timeout_seconds=timeout_seconds, min_interval_seconds=0.0)
    return resolver.lookup_label(iri, ontology=ontology)


def get_envo_term(uri: str, *, timeout_seconds: float = 10.0) -> str:
    """Query EMBL-EBI OLS4 for an ENVO term label (adapted from ``format-input.py``)."""
    return get_ols_label(uri, ontology="envo", timeout_seconds=timeout_seconds)


def _expand_column_term_iri(
    spec: ColumnTermSpec,
    raw_value: str,
    prefixes: Mapping[str, str],
) -> str | None:
    if raw_value == "":
        return None
    if spec.prefix is not None:
        if raw_value.startswith(_URI_SCHEMES):
            return raw_value
        if spec.prefix.startswith(_URI_SCHEMES):
            return spec.prefix + raw_value
        prefix_key = spec.prefix[:-1] if spec.prefix.endswith(":") else spec.prefix
        if prefix_key in prefixes:
            return prefixes[prefix_key] + raw_value
        return None
    try:
        return str(expand_iri(raw_value, prefixes))
    except ConfigError:
        return None


def resolve_row_labels(
    row_values: Mapping[str, str],
    config: TemplateConfig,
    resolver: LabelResolver,
    *,
    row_number: int | None = None,
    row_id: str | None = None,
    strict: bool = False,
) -> tuple[dict[str, str], list[ValidationIssue]]:
    """Resolve human-readable OLS4 labels for ontology IRIs in a single row without mutating inputs."""
    targets: dict[str, tuple[str | None, str | None]] = {}

    def _queue_target(iri: str, ont: str | None, col_name: str | None) -> None:
        if iri not in targets:
            targets[iri] = (ont, col_name)
        elif targets[iri][0] is None and ont is not None:
            targets[iri] = (ont, targets[iri][1] or col_name)

    for stmt in (*config.assertion, *config.provenance):
        if isinstance(stmt.label, LabelOlsSpec) and stmt.label.ols is False:
            continue

        if isinstance(stmt.label, LabelColumnSpec):
            if row_values.get(stmt.label.column, "").strip():
                continue
        elif isinstance(stmt.label, LabelMapSpec) and isinstance(stmt.object, ColumnTermSpec):
            raw_obj = row_values.get(stmt.object.column, "").strip()
            if stmt.label.map.get(raw_obj, "").strip():
                continue

        iri_str: str | None = None
        col_name: str | None = None
        if isinstance(stmt.object, ColumnTermSpec) and stmt.object.as_ == "iri":
            col_name = stmt.object.column
            raw_val = row_values.get(col_name, "").strip()
            iri_str = _expand_column_term_iri(stmt.object, raw_val, config.prefixes)
        elif isinstance(stmt.object, IriRefSpec):
            try:
                iri_str = str(expand_iri(stmt.object.iri, config.prefixes))
            except ConfigError:
                iri_str = None

        if not iri_str:
            continue

        if isinstance(stmt.label, LabelOlsSpec):
            explicit_ont = stmt.label.ols if isinstance(stmt.label.ols, str) else None
            _queue_target(iri_str, explicit_ont, col_name)
        else:
            inferred_ont = infer_ontology_from_iri(iri_str)
            if inferred_ont is not None:
                _queue_target(iri_str, inferred_ont, col_name)

    if config.pubinfo.label is not None:
        for placeholder in _PLACEHOLDER_RE.findall(config.pubinfo.label):
            raw_val = row_values.get(placeholder, "").strip()
            if raw_val.startswith(("http://", "https://")):
                inferred_ont = infer_ontology_from_iri(raw_val)
                if inferred_ont is not None:
                    _queue_target(raw_val, inferred_ont, placeholder)

    resolved: dict[str, str] = {}
    issues: list[ValidationIssue] = []

    for iri_str, (ont, col_name) in targets.items():
        try:
            label = resolver.lookup_label(iri_str, ontology=ont).strip()
            if label:
                resolved[iri_str] = label
        except LabelLookupError as exc:
            issues.append(
                ValidationIssue(
                    row_number=row_number,
                    row_id=row_id,
                    column=col_name,
                    level="ERROR" if strict else "WARNING",
                    message=f"Could not resolve OLS4 label for '{iri_str}': {exc}",
                )
            )

    return resolved, issues
