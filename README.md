# CSV to Nanopublications

Modular Python library and CLI tool (managed with [`uv`](https://docs.astral.sh/uv/)) that converts CSV rows into [Nanopublications](https://nanopub.net/) using declarative YAML template configurations.

---

## Architecture

Core logic lives in `src/csv_to_nanopublications/` and is decoupled from the CLI so validation hooks and future web backends can import the pipeline directly:

| Module | Responsibility |
| --- | --- |
| `auth.py` | Load ORCID/agent URI and RSA private key from JSON safely (`SecretStr`, ISO 7064 Mod 11-2 ORCID validation, placeholder detection). |
| `config.py` | Load and validate YAML template definitions with Pydantic v2 (`TemplateConfig`), verifying prefixes, local nodes, and column references. |
| `reader.py` | Stream CSV rows using Python's stdlib `csv` module (handles Excel UTF-8 BOM `utf-8-sig`, `,` / `;` / `\t` auto-detection, trailing empty Excel columns, and whitespace trimming). |
| `validator.py` | Structural CSV/row validation (`StructuralValidator`) plus `RowValidator` / `ColumnValidatorFn` extension hooks for per-template rules. |
| `labels.py` | Resolve human-readable ontology labels via EMBL-EBI OLS4 (`OlsLabelResolver`), with rate limiting, in-memory cache, and optional JSON disk caching. |
| `builder.py` | Pure function `build_nanopub(row, config, auth)` producing an RDF/Nanopub dataset with zero network calls. |
| `publisher.py` | Signing, local `.trig` export (`dry-run`), test-server publishing (`test`), and live publishing (`publish`) with safety gates. |
| `pipeline.py` | Batch orchestrator returning a structured `BatchReport` and persisting incremental `.jsonl` / `.csv` manifests for crash recovery and deduplication. |
| `cli.py` | Thin CLI entrypoint exposed as `csv-to-nanopubs`. |

---

## Installation

Prerequisites: Python 3.12+ (managed automatically via `.python-version`) and `uv`.

```bash
uv sync
```

Verify installation:

```bash
uv run csv-to-nanopubs --help
```

---

## Credentials Setup

Create a local copy of `nanodashCredentials.json` (do **not** commit real keys—`*.local.json` and `*Credentials.local.json` are gitignored):

```json
{
  "NANOPUB_PRIVATE_KEY": "your-pkcs8-or-pkcs1-or-base64-rsa-private-key",
  "NANOPUB_ORCID": "0000-0001-6534-6609",
  "NANOPUB_NAME": "Your Name"
}
```

- **Dry-run mode** works without real keys: omitting `--credentials` or passing the template `nanodashCredentials.json` generates valid unsigned `.trig` files using a safe placeholder (`https://orcid.org/0000-0000-0000-0000`). Passing real credentials in `dry-run` also signs each nanopublication locally and computes its Trusty URI without making any network calls.
- **Test and live publish modes** require real credentials and reject placeholders immediately.

---

## Usage (All Three Modes)

### 1. Dry-Run (Default — No Network Calls to Nanopub Servers)

Exports `.trig` files and batch manifests (`batch_manifest.jsonl`, `batch_manifest.csv`) locally. By default, ontology IRIs (e.g., ENVO, MeSH) are enriched via EMBL-EBI OLS4 so titles like `Sampling from {locationEcosystem}` and `nt:hasLabelFromApi` triples carry human-readable labels:

```bash
uv run csv-to-nanopubs declareCollectionSample.yaml exampleSample.csv \
  --credentials nanodashCredentials.json \
  --mode dry-run \
  --label-cache ./output/ols_label_cache.json \
  --output-dir ./output
```

To run completely offline without querying OLS4, pass `--no-resolve-labels` (or point `--label-cache` to a pre-populated JSON cache):

```bash
uv run csv-to-nanopubs declareCollectionSample.yaml exampleSample.csv --no-resolve-labels
```

### 2. Test Server Mode (Non-Permanent)

Publishes to the Nanopub test registry (`https://test.registry.knowledgepixels.com/np/`). Use `--limit` to test a small slice first:

```bash
uv run csv-to-nanopubs declareCollectionSample.yaml exampleSample.csv \
  --credentials nanodashCredentials.local.json \
  --mode test \
  --limit 1 \
  --output-dir ./output_test
```

### 3. Live Network Mode (Permanent)

Live publication requires **both** `--mode publish` and `--confirm-live` so accidental publishing is impossible. Pass `--manifest` to enable automatic skipping of previously published rows across resumed runs:

```bash
uv run csv-to-nanopubs declareCollectionSample.yaml exampleSample.csv \
  --credentials nanodashCredentials.local.json \
  --mode publish \
  --confirm-live \
  --manifest ./output_live/batch_manifest.jsonl \
  --output-dir ./output_live
```

Add `--force` to bypass manifest deduplication if you intentionally want to republish rows.

---

## YAML Template Contract

Each template YAML file (see [declareCollectionSample.yaml](declareCollectionSample.yaml)) defines:

- `name`: Human-readable template name (optional metadata: `limitation`, `exampleCsv`).
- `id_column` *(optional)*: CSV column used as row identifier in manifests and filenames (falls back to `line-<N>` when omitted).
- `templates`: Nanodash template URIs (`assertion`, `provenance`, and `pubinfo` list) written to `pubinfo`.
- `license`: License IRI written via `dcterms:license`.
- `prefixes`: Prefix map (`prefix: namespace_uri`) used to expand CURIEs in `assertion`/`provenance` and bound on the serialized TriG output.
- `columns`: List of `{name, type, required, unique, warn_duplicates}`.
- `derived` *(optional)*: Derived coordinate fields (`{name, coordinates: {latitude, longitude, altitude?}, warn_duplicates}`).
- `nodes` *(optional)*: Local resource names instantiated inside the nanopublication's namespace (e.g. `sample`, `sampleMaterial`, `sampleLocation`).
- `assertion` / `provenance`: Triple specs with `subject`, `predicate`, `object` (`@assertion`, node name, `{node: ...}`, `{iri: ...}`, `{column: ..., as: iri|literal, prefix?: ..., datatype?: ...}`), and optional `label` (`{column: ...}`, `{map: ...}`, or `{ols: true|false|"<ontology_id>"}`) written as `nt:hasLabelFromApi`. Optional empty columns are skipped automatically.
- `pubinfo` *(optional)*: `{label: "...{Column}...", introduces: "<node>"}`.

---

## Ontology Label Lookup (OLS4) & Caching

`labels.py` adapts the double-encoded EMBL-EBI OLS4 lookup pattern (`quote(quote(iri, safe=""), safe="")`) into `OlsLabelResolver`:

- **Automatic ontology inference:** Recognizes OBO Foundry PURLs (`http(s)://purl.obolibrary.org/obo/<ONT>_<ID>` such as `ENVO`, `BTO`, `CHEBI`, `GO`) plus `MeSH`, `EFO`, `EDAM`, and `SIO` IRIs, with a `/ols4/api/terms?iri=...` fallback when needed. Non-ontology URLs (ORCID, GitHub, iNaturalist, ChecklistBank, Nanopub) are never queried unless explicitly marked `label: {ols: true}` or `label: {ols: "<ontology>"}` in YAML.
- **Pure `builder.py`:** Label resolution happens during batch enrichment (`pipeline.py` / `resolve_row_labels()`) without mutating raw CSV column values—so assertion statements preserve exact `URIRef` objects while `pubinfo.label` placeholders and `nt:hasLabelFromApi` receive human-readable labels.
- **Caching & rate limiting:** Repeated IRIs within a batch hit the in-memory cache (respecting a 0.2s minimum interval between HTTP calls, max 5 req/s per EBI guidelines). Passing `--label-cache path/to/cache.json` persists resolved labels across runs and enables offline dry-runs from a pre-populated JSON file.
- **Graceful degradation vs. `--strict-labels`:** By default, lookup failures emit a `WARNING` and fall back to the raw IRI without aborting the batch. Pass `--strict-labels` to treat failed lookups as `validation_error`.
- **CLI flags:** `--resolve-labels` *(default)* / `--no-resolve-labels`, `--label-cache PATH`, `--strict-labels`.

---

## Extending Validation & Library Usage

### Adding Custom Validation Rules

`StructuralValidator` checks structural invariants (missing columns, required cells, decimal comma normalization, latitude/longitude bounds, valid IRI syntax for unprefixed IRI columns, and uniqueness). To attach template-specific or ontology rules (e.g., MeSH/ENVO/UCUM regexes or API checks), pass `column_validators` keyed by column `type`, or implement the `RowValidator` protocol:

```python
from csv_to_nanopublications import StructuralValidator, run_pipeline
from csv_to_nanopublications.config import ColumnSpec

def check_ucum(value: str, col: ColumnSpec) -> tuple[str, str | None]:
    if "[" not in value or "]" not in value:
        return value, f"expected unit bracket in {col.name}"
    return value, None

validator = StructuralValidator(column_validators={"ucum": check_ucum})
report = run_pipeline(
    "declareCollectionSample.yaml",
    "exampleSample.csv",
    validator=validator,
)
```

### Direct Python Import (For Web Services)

```python
from csv_to_nanopublications import (
    build_nanopub,
    load_config,
    load_credentials,
    process_nanopub,
    PublishMode,
)

config = load_config("declareCollectionSample.yaml")
auth = load_credentials(None, allow_placeholder=True)
np = build_nanopub(row_dict, config, auth)
outcome = process_nanopub(np, auth=auth, mode=PublishMode.DRY_RUN)
```

---

## Development & Testing

Run the unit and integration test suite (no live network requests are made):

```bash
uv run pytest -v
```

*Note: `non-working code/` is retained untouched for reference during PR review.*
