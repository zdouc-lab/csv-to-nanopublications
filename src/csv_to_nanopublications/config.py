"""YAML template configuration schema, validation, and IRI expansion."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from rdflib import URIRef

_URI_SCHEMES = ("http://", "https://", "urn:")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]+)\}")


class ConfigError(ValueError):
    """Raised when a YAML template config cannot be parsed or fails schema validation."""


def _is_full_uri(value: str) -> bool:
    return value.startswith(_URI_SCHEMES)


def _validate_uri_string(value: str, label: str) -> str:
    stripped = value.strip()
    if not stripped or not _is_full_uri(stripped) or any(ch.isspace() for ch in stripped):
        raise ValueError(f"{label} must be a valid URI without whitespace; got {value!r}")
    return stripped


def expand_iri(value: str, prefixes: Mapping[str, str]) -> URIRef:
    """Expand a full URI or CURIE (``prefix:local``) using declared YAML prefixes."""
    stripped = value.strip()
    if not stripped:
        raise ConfigError("IRI value cannot be empty.")
    if any(ch.isspace() for ch in stripped):
        raise ConfigError(f"IRI cannot contain whitespace: {value!r}")
    if _is_full_uri(stripped):
        return URIRef(stripped)
    if ":" not in stripped:
        raise ConfigError(f"IRI '{value}' is neither a full URI nor a 'prefix:local' CURIE.")
    prefix, local_part = stripped.split(":", 1)
    if prefix not in prefixes:
        raise ConfigError(f"Unknown prefix '{prefix}' referenced by '{value}'.")
    return URIRef(prefixes[prefix] + local_part)


class TemplatesSpec(BaseModel):
    """Nanodash template URIs written into pubinfo."""

    model_config = ConfigDict(extra="forbid")

    assertion: str
    provenance: str
    pubinfo: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_uris(self) -> TemplatesSpec:
        self.assertion = _validate_uri_string(self.assertion, "templates.assertion")
        self.provenance = _validate_uri_string(self.provenance, "templates.provenance")
        self.pubinfo = [
            _validate_uri_string(uri, f"templates.pubinfo[{idx}]")
            for idx, uri in enumerate(self.pubinfo)
        ]
        return self


class ColumnSpec(BaseModel):
    """Schema entry for a single CSV input column."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    type: str = Field(default="text", min_length=1)
    required: bool = False
    unique: bool = False
    warn_duplicates: bool = False


class CoordinatesDerivedSpec(BaseModel):
    """Coordinate synthesis inputs for a derived location string."""

    model_config = ConfigDict(extra="forbid")

    latitude: str = Field(min_length=1)
    longitude: str = Field(min_length=1)
    altitude: str | None = None


class DerivedSpec(BaseModel):
    """Derived field built from validated input columns."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    coordinates: CoordinatesDerivedSpec
    warn_duplicates: bool = False


class NodeRefSpec(BaseModel):
    """Reference to a local nanopub node declared under ``nodes``."""

    model_config = ConfigDict(extra="forbid")

    node: str = Field(min_length=1)


class IriRefSpec(BaseModel):
    """Fixed IRI or CURIE constant in an RDF statement."""

    model_config = ConfigDict(extra="forbid")

    iri: str = Field(min_length=1)


class ColumnTermSpec(BaseModel):
    """CSV column value mapped to either an RDF literal or an IRI."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    column: str = Field(min_length=1)
    as_: Literal["iri", "literal"] = Field(alias="as")
    prefix: str | None = None
    datatype: str | None = None

    @model_validator(mode="after")
    def _validate_term_options(self) -> ColumnTermSpec:
        if self.as_ == "iri" and self.datatype is not None:
            raise ValueError("'datatype' can only be specified when 'as: literal'.")
        if self.as_ == "literal" and self.prefix is not None:
            raise ValueError("'prefix' can only be specified when 'as: iri'.")
        return self


class LabelColumnSpec(BaseModel):
    """Display label read from another column for ``nt:hasLabelFromApi``."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(min_length=1)


class LabelMapSpec(BaseModel):
    """Display label looked up from a fixed dictionary for ``nt:hasLabelFromApi``."""

    model_config = ConfigDict(extra="forbid")

    map: dict[str, str]


class LabelOlsSpec(BaseModel):
    """Display label configuration for EMBL-EBI OLS4 lookup (``true``, ``false``, or ontology ID)."""

    model_config = ConfigDict(extra="forbid")

    ols: bool | str

    @model_validator(mode="after")
    def _validate_ols_value(self) -> LabelOlsSpec:
        if isinstance(self.ols, str):
            stripped = self.ols.strip()
            if not stripped:
                raise ValueError("'label.ols' ontology ID cannot be empty.")
            self.ols = stripped
        return self


TermSpec = Union[str, NodeRefSpec, IriRefSpec, ColumnTermSpec]
LabelSpec = Union[LabelColumnSpec, LabelMapSpec, LabelOlsSpec]


class StatementSpec(BaseModel):
    """Declarative triple pattern in assertion or provenance."""

    model_config = ConfigDict(extra="forbid")

    subject: TermSpec
    predicate: str = Field(min_length=1)
    object: TermSpec
    label: LabelSpec | None = None


class PubinfoSpec(BaseModel):
    """Optional publication-info template metadata."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = None
    introduces: str | None = None


class TemplateConfig(BaseModel):
    """Validated template configuration loaded from a YAML file."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    limitation: str | None = None
    exampleCsv: str | None = None
    id_column: str | None = None
    templates: TemplatesSpec
    license: str
    prefixes: dict[str, str] = Field(default_factory=dict)
    columns: list[ColumnSpec] = Field(min_length=1)
    derived: list[DerivedSpec] = Field(default_factory=list)
    nodes: list[str] = Field(default_factory=list)
    assertion: list[StatementSpec] = Field(min_length=1)
    provenance: list[StatementSpec] = Field(default_factory=list)
    pubinfo: PubinfoSpec = Field(default_factory=PubinfoSpec)

    @model_validator(mode="after")
    def _validate_cross_references(self) -> TemplateConfig:
        self.license = _validate_uri_string(self.license, "license")

        for prefix_name, ns_uri in self.prefixes.items():
            _validate_uri_string(ns_uri, f"prefixes.{prefix_name}")

        col_names = {col.name for col in self.columns}
        if len(col_names) != len(self.columns):
            raise ValueError("Duplicate column names found in 'columns'.")

        derived_names = {d.name for d in self.derived}
        if len(derived_names) != len(self.derived):
            raise ValueError("Duplicate derived field names found in 'derived'.")

        overlap = col_names & derived_names
        if overlap:
            raise ValueError(
                f"Name(s) cannot appear in both 'columns' and 'derived': {', '.join(sorted(overlap))}"
            )

        known_fields = col_names | derived_names
        known_nodes = set(self.nodes)

        if self.id_column is not None and self.id_column not in known_fields:
            raise ValueError(f"id_column '{self.id_column}' is not declared in 'columns'.")

        for d in self.derived:
            coords = d.coordinates
            for coord_field in (coords.latitude, coords.longitude):
                if coord_field not in col_names:
                    raise ValueError(
                        f"Derived field '{d.name}' references unknown column '{coord_field}'."
                    )
            if coords.altitude is not None and coords.altitude not in col_names:
                raise ValueError(
                    f"Derived field '{d.name}' references unknown altitude column '{coords.altitude}'."
                )

        def _validate_prefix_ref(prefix_ref: str) -> None:
            if _is_full_uri(prefix_ref):
                _validate_uri_string(prefix_ref, "prefix")
                return
            key = prefix_ref[:-1] if prefix_ref.endswith(":") else prefix_ref
            if key not in self.prefixes:
                raise ValueError(f"Unknown prefix '{prefix_ref}' in column mapping.")

        def _validate_term(term: TermSpec, ctx: str) -> None:
            if isinstance(term, str):
                if term != "@assertion" and term not in known_nodes:
                    raise ValueError(f"{ctx} references unknown node '{term}' (declare under 'nodes').")
            elif isinstance(term, NodeRefSpec):
                if term.node not in known_nodes:
                    raise ValueError(f"{ctx} references unknown node '{term.node}' (declare under 'nodes').")
            elif isinstance(term, IriRefSpec):
                expand_iri(term.iri, self.prefixes)
            elif isinstance(term, ColumnTermSpec):
                if term.column not in known_fields:
                    raise ValueError(f"{ctx} references unknown column/derived field '{term.column}'.")
                if term.prefix is not None:
                    _validate_prefix_ref(term.prefix)
                if term.datatype is not None:
                    expand_iri(term.datatype, self.prefixes)

        for section_name, stmts in (("assertion", self.assertion), ("provenance", self.provenance)):
            for idx, stmt in enumerate(stmts):
                _validate_term(stmt.subject, f"{section_name}[{idx}].subject")
                expand_iri(stmt.predicate, self.prefixes)
                _validate_term(stmt.object, f"{section_name}[{idx}].object")
                if isinstance(stmt.label, LabelColumnSpec) and stmt.label.column not in known_fields:
                    raise ValueError(
                        f"{section_name}[{idx}].label references unknown column '{stmt.label.column}'."
                    )

        if self.pubinfo.introduces is not None and self.pubinfo.introduces not in known_nodes:
            raise ValueError(
                f"pubinfo.introduces references unknown node '{self.pubinfo.introduces}'."
            )
        if self.pubinfo.label is not None:
            for placeholder in _PLACEHOLDER_RE.findall(self.pubinfo.label):
                if placeholder not in known_fields:
                    raise ValueError(
                        f"pubinfo.label placeholder '{{{placeholder}}}' is not a known column or derived field."
                    )

        return self

    def column_map(self) -> dict[str, ColumnSpec]:
        """Return a lookup dictionary mapping column names to ``ColumnSpec``."""
        return {col.name: col for col in self.columns}

    def iri_columns(self) -> set[str]:
        """Return names of columns mapped directly as unprefixed IRIs."""
        names: set[str] = set()
        for stmt in (*self.assertion, *self.provenance):
            for term in (stmt.subject, stmt.object):
                if isinstance(term, ColumnTermSpec) and term.as_ == "iri" and term.prefix is None:
                    names.add(term.column)
        return names


def load_config(path: Path | str) -> TemplateConfig:
    """Load and validate a YAML template configuration file."""
    cfg_path = Path(path)
    try:
        raw_text = cfg_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Could not read config file '{cfg_path}': {exc}") from exc

    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML syntax in '{cfg_path}': {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"Config '{cfg_path}' must parse to a YAML mapping/object.")

    try:
        return TemplateConfig.model_validate(data)
    except (ValidationError, ValueError) as exc:
        raise ConfigError(f"Invalid template config '{cfg_path}': {exc}") from exc
