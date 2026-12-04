"""Library-first package to convert CSV rows into Nanopublications using YAML templates."""

from csv_to_nanopublications.auth import (
    CredentialsError,
    SigningAuth,
    load_credentials,
    normalize_orcid,
    orcid_checksum_ok,
)
from csv_to_nanopublications.builder import build_nanopub, compute_derived_values
from csv_to_nanopublications.config import ConfigError, TemplateConfig, expand_iri, load_config
from csv_to_nanopublications.labels import (
    LabelLookupError,
    LabelResolver,
    OlsLabelResolver,
    OntologyTerm,
    double_encode_iri,
    get_envo_term,
    get_ols_label,
    infer_ontology_from_iri,
    resolve_row_labels,
)
from csv_to_nanopublications.pipeline import (
    BatchReport,
    RowResult,
    compute_row_hash,
    run_pipeline,
)
from csv_to_nanopublications.publisher import (
    PublishMode,
    PublishOutcome,
    PublishSafetyError,
    process_nanopub,
)
from csv_to_nanopublications.reader import CSVReadError, CSVRow, detect_delimiter, read_csv
from csv_to_nanopublications.validator import (
    ColumnValidatorFn,
    RowValidationResult,
    RowValidator,
    StructuralValidator,
    ValidationIssue,
)

__all__ = [
    "BatchReport",
    "CSVReadError",
    "CSVRow",
    "ColumnValidatorFn",
    "ConfigError",
    "CredentialsError",
    "LabelLookupError",
    "LabelResolver",
    "OlsLabelResolver",
    "OntologyTerm",
    "PublishMode",
    "PublishOutcome",
    "PublishSafetyError",
    "RowResult",
    "RowValidationResult",
    "RowValidator",
    "SigningAuth",
    "StructuralValidator",
    "TemplateConfig",
    "ValidationIssue",
    "build_nanopub",
    "compute_derived_values",
    "compute_row_hash",
    "detect_delimiter",
    "double_encode_iri",
    "expand_iri",
    "get_envo_term",
    "get_ols_label",
    "infer_ontology_from_iri",
    "load_config",
    "load_credentials",
    "normalize_orcid",
    "orcid_checksum_ok",
    "process_nanopub",
    "read_csv",
    "resolve_row_labels",
    "run_pipeline",
]
