"""Pure RDF nanopublication construction from a CSV row and YAML template config."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timezone

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, FOAF, RDFS, XSD

from csv_to_nanopublications.auth import SigningAuth
from csv_to_nanopublications.config import (
    ColumnTermSpec,
    ConfigError,
    DerivedSpec,
    IriRefSpec,
    LabelColumnSpec,
    LabelMapSpec,
    LabelOlsSpec,
    NodeRefSpec,
    StatementSpec,
    TemplateConfig,
    TermSpec,
    expand_iri,
)
from nanopub import Nanopub, NanopubConf
from nanopub.namespaces import NTEMPLATE, NPX

NT = NTEMPLATE
_URI_PREFIXES = ("http://", "https://", "urn:")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]+)\}")


def _normalize_decimal(raw: str) -> str:
    return raw.strip().replace(",", ".").replace(" ", "")


def _with_sign(number_text: str) -> str:
    if number_text.startswith(("+", "-")):
        return number_text
    return "+" + number_text


def compute_derived_value(derived: DerivedSpec, row: Mapping[str, str]) -> str:
    """Compute a single derived value (currently ``coordinates``) from a row mapping."""
    coords = derived.coordinates
    lat_raw = row.get(coords.latitude, "").strip()
    lon_raw = row.get(coords.longitude, "").strip()
    if not lat_raw or not lon_raw:
        return ""
    value = _with_sign(_normalize_decimal(lat_raw)) + _with_sign(_normalize_decimal(lon_raw))
    if coords.altitude is not None:
        alt_raw = row.get(coords.altitude, "").strip()
        if alt_raw:
            value += _with_sign(_normalize_decimal(alt_raw))
    return value


def compute_derived_values(row: Mapping[str, str], config: TemplateConfig) -> dict[str, str]:
    """Return a copy of ``row`` populated with all derived fields from ``config``."""
    enriched = dict(row)
    for derived in config.derived:
        if derived.name not in enriched or enriched[derived.name] == "":
            enriched[derived.name] = compute_derived_value(derived, enriched)
    return enriched


def _resolve_prefixed_iri(raw_value: str, prefix_spec: str, prefixes: Mapping[str, str]) -> URIRef:
    if raw_value.startswith(_URI_PREFIXES):
        return URIRef(raw_value)
    if prefix_spec.startswith(_URI_PREFIXES):
        return URIRef(prefix_spec + raw_value)
    prefix_key = prefix_spec[:-1] if prefix_spec.endswith(":") else prefix_spec
    if prefix_key not in prefixes:
        raise ValueError(f"Unknown prefix '{prefix_spec}' while resolving column IRI.")
    return URIRef(prefixes[prefix_key] + raw_value)


def _resolve_term(
    spec: TermSpec,
    row: Mapping[str, str],
    config: TemplateConfig,
    np: Nanopub,
) -> URIRef | Literal | None:
    if isinstance(spec, str):
        if spec == "@assertion":
            return np.metadata.assertion
        if spec in config.nodes:
            return np.metadata.namespace[spec]
        raise ValueError(f"Unknown node '{spec}' in template config.")

    if isinstance(spec, NodeRefSpec):
        if spec.node not in config.nodes:
            raise ValueError(f"Unknown node '{spec.node}' in template config.")
        return np.metadata.namespace[spec.node]

    if isinstance(spec, IriRefSpec):
        return expand_iri(spec.iri, config.prefixes)

    if isinstance(spec, ColumnTermSpec):
        value = row.get(spec.column, "").strip()
        if value == "":
            return None
        if spec.as_ == "literal":
            if spec.datatype is not None:
                return Literal(value, datatype=expand_iri(spec.datatype, config.prefixes))
            return Literal(value)
        if spec.prefix is not None:
            return _resolve_prefixed_iri(value, spec.prefix, config.prefixes)
        return expand_iri(value, config.prefixes)

    raise ValueError(f"Unsupported term spec: {spec!r}")


def _resolve_label(
    statement: StatementSpec,
    row: Mapping[str, str],
    *,
    resolved_labels: Mapping[str, str] | None = None,
    obj: URIRef | Literal | None = None,
) -> str:
    if isinstance(statement.label, LabelColumnSpec):
        static_val = row.get(statement.label.column, "").strip()
        if static_val:
            return static_val
    elif isinstance(statement.label, LabelMapSpec):
        if isinstance(statement.object, ColumnTermSpec):
            raw_val = row.get(statement.object.column, "").strip()
            mapped_val = statement.label.map.get(raw_val, "").strip()
            if mapped_val:
                return mapped_val
    elif isinstance(statement.label, LabelOlsSpec) and statement.label.ols is False:
        return ""

    if resolved_labels is not None and isinstance(obj, URIRef):
        return resolved_labels.get(str(obj), "").strip()
    return ""


def _add_statements(
    statements: list[StatementSpec],
    target_graph: Graph,
    row: Mapping[str, str],
    config: TemplateConfig,
    np: Nanopub,
    *,
    resolved_labels: Mapping[str, str] | None = None,
) -> None:
    for stmt in statements:
        subject = _resolve_term(stmt.subject, row, config, np)
        predicate = expand_iri(stmt.predicate, config.prefixes)
        obj = _resolve_term(stmt.object, row, config, np)
        if subject is None or obj is None:
            continue
        target_graph.add((subject, predicate, obj))

        label_text = _resolve_label(stmt, row, resolved_labels=resolved_labels, obj=obj)
        if label_text and isinstance(obj, URIRef):
            np.pubinfo.add((obj, NT.hasLabelFromApi, Literal(label_text)))


def _column_iri_lookup(config: TemplateConfig) -> dict[str, ColumnTermSpec]:
    mapping: dict[str, ColumnTermSpec] = {}
    for stmt in (*config.assertion, *config.provenance):
        for term in (stmt.subject, stmt.object):
            if isinstance(term, ColumnTermSpec) and term.as_ == "iri":
                mapping.setdefault(term.column, term)
    return mapping


def _fill_placeholders(
    template_text: str,
    row: Mapping[str, str],
    *,
    config: TemplateConfig | None = None,
    resolved_labels: Mapping[str, str] | None = None,
) -> str:
    iri_specs = _column_iri_lookup(config) if config is not None else {}

    def _replace(match: re.Match[str]) -> str:
        col_name = match.group(1)
        raw = str(row.get(col_name, ""))
        if not resolved_labels:
            return raw
        stripped = raw.strip()
        if stripped in resolved_labels:
            return resolved_labels[stripped]
        if config is not None and col_name in iri_specs and stripped:
            spec = iri_specs[col_name]
            try:
                if spec.prefix is not None:
                    expanded = str(_resolve_prefixed_iri(stripped, spec.prefix, config.prefixes))
                else:
                    expanded = str(expand_iri(stripped, config.prefixes))
            except (ConfigError, ValueError):
                expanded = ""
            if expanded and expanded in resolved_labels:
                return resolved_labels[expanded]
        return raw

    return _PLACEHOLDER_RE.sub(_replace, template_text)


def build_nanopub(
    row: Mapping[str, str],
    config: TemplateConfig,
    auth: SigningAuth,
    *,
    use_test_server: bool = True,
    created_at: datetime | None = None,
    resolved_labels: Mapping[str, str] | None = None,
) -> Nanopub:
    """Build an unsigned ``Nanopub`` instance from a row, template config, and auth context.

    This function performs no network I/O and writes no files.
    """
    enriched_row = compute_derived_values(row, config)

    conf = NanopubConf(
        profile=auth.to_nanopub_profile() if auth.can_sign else None,
        use_test_server=use_test_server,
        add_prov_generated_time=False,
        add_pubinfo_generated_time=False,
        attribute_assertion_to_profile=False,
        attribute_publication_to_profile=False,
    )
    np = Nanopub(conf=conf)

    # Bind clean standard and config-declared prefixes for deterministic TriG serialization.
    # Leave `this` and `sub` unbound until `np.sign()` so `replace_trusty_in_graph`
    # does not generate `sub1:` on prefix collision.
    np.rdf.bind("temp", np.metadata.namespace, replace=False)
    np.rdf.bind("nt", NT, replace=True)
    np.rdf.bind("rdfs", RDFS, replace=True)
    np.rdf.bind("xsd", XSD, replace=True)
    for prefix_name, ns_uri in config.prefixes.items():
        np.rdf.bind(prefix_name, Namespace(ns_uri), replace=True)

    _add_statements(
        config.assertion,
        np.assertion,
        enriched_row,
        config,
        np,
        resolved_labels=resolved_labels,
    )
    _add_statements(
        config.provenance,
        np.provenance,
        enriched_row,
        config,
        np,
        resolved_labels=resolved_labels,
    )

    this_np = np.metadata.np_uri
    if config.pubinfo.label is not None:
        rendered_label = _fill_placeholders(
            config.pubinfo.label,
            enriched_row,
            config=config,
            resolved_labels=resolved_labels,
        )
        np.pubinfo.add((this_np, RDFS.label, Literal(rendered_label)))
    if config.pubinfo.introduces is not None:
        np.pubinfo.add(
            (this_np, NPX.introduces, np.metadata.namespace[config.pubinfo.introduces])
        )

    np.pubinfo.add((this_np, DCTERMS.license, URIRef(config.license)))
    np.pubinfo.add((this_np, NT.wasCreatedFromTemplate, URIRef(config.templates.assertion)))
    np.pubinfo.add(
        (this_np, NT.wasCreatedFromProvenanceTemplate, URIRef(config.templates.provenance))
    )
    for pubinfo_tpl in config.templates.pubinfo:
        np.pubinfo.add((this_np, NT.wasCreatedFromPubinfoTemplate, URIRef(pubinfo_tpl)))

    creator_uri = URIRef(auth.orcid_uri)
    ts = created_at or datetime.now(timezone.utc)
    ts_utc = ts.astimezone(timezone.utc)
    formatted_ts = ts_utc.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    np.pubinfo.add((this_np, DCTERMS.creator, creator_uri))
    np.pubinfo.add((creator_uri, FOAF.name, Literal(auth.name)))
    np.pubinfo.add((this_np, DCTERMS.created, Literal(formatted_ts, datatype=XSD.dateTime)))

    return np
