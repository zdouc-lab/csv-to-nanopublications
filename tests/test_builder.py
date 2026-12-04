"""Tests for pure RDF nanopublication construction and semantic fidelity."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from rdflib import Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, FOAF, PROV, RDF, RDFS, XSD

from csv_to_nanopublications.auth import load_credentials
from csv_to_nanopublications.builder import NT, build_nanopub
from csv_to_nanopublications.config import load_config
from csv_to_nanopublications.reader import read_csv
from csv_to_nanopublications.validator import StructuralValidator

REPO_ROOT = Path(__file__).resolve().parents[1]
BIO = Namespace("https://w3id.org/spaces/biodiversity/r/ontology/")
KPXL = Namespace("https://w3id.org/kpxl/biodiv/terms/")
NPX = Namespace("http://purl.org/nanopub/x/")
SCHEMA = Namespace("https://schema.org/")


def test_build_nanopub_exact_rdf_semantics_for_example_sample() -> None:
    cfg = load_config(REPO_ROOT / "declareCollectionSample.yaml")
    _, rows_iter = read_csv(REPO_ROOT / "exampleSample.csv", id_column=cfg.id_column)
    validated = StructuralValidator().validate_row(next(rows_iter), cfg)
    auth = load_credentials(REPO_ROOT / "nanodashCredentials.json", allow_placeholder=True)
    fixed_time = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)

    np = build_nanopub(validated.values, cfg, auth, use_test_server=True, created_at=fixed_time)
    assert np.is_valid

    sub = np.metadata.namespace
    sample = sub["sample"]
    sample_mat = sub["sampleMaterial"]
    sample_loc = sub["sampleLocation"]

    # Named graphs: Head, assertion, provenance, pubinfo
    assert len(np.head) == 4
    assert len(np.assertion) == 19
    assert len(np.provenance) == 1

    # Key assertion triples & exact URIRef vs Literal distinction
    assert (sample, RDF.type, BIO.Sample) in np.assertion
    assert (sample, URIRef("https://w3id.org/biolink/vocab/timepoint"), Literal("2026-09-24T12:00:00")) in np.assertion
    assert (sample, BIO.hasSamplingPermit, Literal("ABC123")) in np.assertion
    assert (sample, BIO.hasSamplingPurpose, URIRef("http://id.nlm.nih.gov/mesh/D044822")) in np.assertion
    assert (sample, SCHEMA.contactPoint, URIRef("https://orcid.org/0000-0001-6534-6609")) in np.assertion
    assert (sample, BIO.hasSampleMaterial, sample_mat) in np.assertion
    assert (sample_mat, RDF.type, URIRef("http://purl.obolibrary.org/obo/ENVO_00002263")) in np.assertion
    assert (sample_mat, BIO.hasPh, Literal("7.0 [pH]")) in np.assertion
    assert (sample_mat, BIO.hasConductivity, Literal("0.5 [mS]")) in np.assertion
    assert (sample, BIO.hasSamplingLocation, sample_loc) in np.assertion
    assert (sample_loc, KPXL.hasLocationCoordinates, Literal("+46.857222+12.860833+1200")) in np.assertion
    assert (sample_loc, BIO.hasEcosystem, URIRef("http://purl.obolibrary.org/obo/ENVO_01000246")) in np.assertion
    assert (np.metadata.assertion, RDFS.comment, Literal("A made-up example")) in np.assertion

    # Provenance triple
    assert (
        np.metadata.assertion,
        PROV.wasAttributedTo,
        URIRef("https://orcid.org/0000-0001-6534-6609"),
    ) in np.provenance

    # Pubinfo triples (license, templates, creator, created, introduces, label)
    this_np = np.metadata.np_uri
    assert (this_np, DCTERMS.license, URIRef("https://creativecommons.org/licenses/by/4.0/")) in np.pubinfo
    assert (this_np, NPX.introduces, sample) in np.pubinfo
    assert (
        this_np,
        NT.wasCreatedFromTemplate,
        URIRef("https://w3id.org/np/RAyOtfYXfHqR1x1uuK0N7hMUxfUkD6RJDBbUy-KSeWQ3k/template"),
    ) in np.pubinfo
    assert (
        this_np,
        NT.wasCreatedFromProvenanceTemplate,
        URIRef("https://w3id.org/np/RA7lSq6MuK_TIC6JMSHvLtee3lpLoZDOqLJCLXevnrPoU"),
    ) in np.pubinfo
    assert (this_np, DCTERMS.creator, URIRef("https://orcid.org/0000-0000-0000-0000")) in np.pubinfo
    assert (
        this_np,
        DCTERMS.created,
        Literal("2026-12-03T12:00:00.000Z", datatype=XSD.dateTime),
    ) in np.pubinfo


def test_optional_empty_columns_are_skipped_and_labels_added(tmp_path: Path) -> None:
    yaml_text = """
name: "Label & Datatype Test"
templates:
  assertion: "https://example.org/tpl/assertion"
  provenance: "https://example.org/tpl/prov"
  pubinfo: []
license: "https://creativecommons.org/licenses/by/4.0/"
prefixes:
  rdf: "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  rdfs: "http://www.w3.org/2000/01/rdf-schema#"
  prov: "http://www.w3.org/ns/prov#"
  xsd: "http://www.w3.org/2001/XMLSchema#"
  mesh: "http://id.nlm.nih.gov/mesh/"
  orcid: "https://orcid.org/"
columns:
  - name: "purpose"
    type: text
    required: true
  - name: "optionalNote"
    type: text
    required: false
  - name: "count"
    type: number
    required: true
  - name: "collector"
    type: text
    required: true
nodes:
  - sample
assertion:
  - subject: sample
    predicate: "https://example.org/purpose"
    object: {column: "purpose", as: iri, prefix: "mesh:"}
    label:
      map:
        "D044822": "Biodiversity"
  - subject: sample
    predicate: "https://example.org/count"
    object: {column: "count", as: literal, datatype: "xsd:integer"}
  - subject: "@assertion"
    predicate: rdfs:comment
    object: {column: "optionalNote", as: literal}
provenance:
  - subject: "@assertion"
    predicate: prov:wasAttributedTo
    object: {column: "collector", as: iri, prefix: "orcid:"}
pubinfo:
  label: "Count {count}"
  introduces: sample
"""
    cfg_path = tmp_path / "tpl.yaml"
    cfg_path.write_text(yaml_text, encoding="utf-8")
    cfg = load_config(cfg_path)
    auth = load_credentials(None, allow_placeholder=True)

    np = build_nanopub(
        {"purpose": "D044822", "optionalNote": "", "count": "5", "collector": "0000-0001-6534-6609"},
        cfg,
        auth,
    )
    assert len(np.assertion) == 2  # optionalNote skipped
    assert (
        np.metadata.namespace["sample"],
        URIRef("https://example.org/count"),
        Literal("5", datatype=XSD.integer),
    ) in np.assertion
    assert (
        URIRef("http://id.nlm.nih.gov/mesh/D044822"),
        NT.hasLabelFromApi,
        Literal("Biodiversity"),
    ) in np.pubinfo
    assert (
        np.metadata.assertion,
        PROV.wasAttributedTo,
        URIRef("https://orcid.org/0000-0001-6534-6609"),
    ) in np.provenance
    assert (
        URIRef("https://orcid.org/0000-0000-0000-0000"),
        FOAF.name,
        Literal("Dry-Run Placeholder"),
    ) in np.pubinfo


def test_build_nanopub_with_resolved_labels_preserves_purity() -> None:
    cfg = load_config(REPO_ROOT / "declareCollectionSample.yaml")
    _, rows_iter = read_csv(REPO_ROOT / "exampleSample.csv", id_column=cfg.id_column)
    validated = StructuralValidator().validate_row(next(rows_iter), cfg)
    row_copy = dict(validated.values)
    auth = load_credentials(REPO_ROOT / "nanodashCredentials.json", allow_placeholder=True)

    resolved_labels = {
        "http://id.nlm.nih.gov/mesh/D044822": "Biodiversity",
        "http://purl.obolibrary.org/obo/ENVO_00002263": "garden soil",
        "http://purl.obolibrary.org/obo/ENVO_01000246": "village biome",
    }
    np = build_nanopub(validated.values, cfg, auth, resolved_labels=resolved_labels)

    assert validated.values == row_copy
    assert (
        np.metadata.namespace["sampleLocation"],
        BIO.hasEcosystem,
        URIRef("http://purl.obolibrary.org/obo/ENVO_01000246"),
    ) in np.assertion
    assert (np.metadata.np_uri, RDFS.label, Literal("Sampling from village biome")) in np.pubinfo
    assert (
        URIRef("http://id.nlm.nih.gov/mesh/D044822"),
        NT.hasLabelFromApi,
        Literal("Biodiversity"),
    ) in np.pubinfo
    assert (
        URIRef("http://purl.obolibrary.org/obo/ENVO_00002263"),
        NT.hasLabelFromApi,
        Literal("garden soil"),
    ) in np.pubinfo
    assert (
        URIRef("http://purl.obolibrary.org/obo/ENVO_01000246"),
        NT.hasLabelFromApi,
        Literal("village biome"),
    ) in np.pubinfo
