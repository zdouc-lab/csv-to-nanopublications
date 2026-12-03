"""Turn one (validated) row into a nanopublication, as the config describes it."""

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from nanopub import Nanopub, NanopubConf
from rdflib import Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, FOAF, RDFS, XSD

from csv2np.config import expand_iri
from csv2np.table import LINE

NT = Namespace("https://w3id.org/np/o/ntemplate/")
NPX = Namespace("http://purl.org/nanopub/x/")


@dataclass
class Built:
    line: int  # line of the row in the CSV file
    title: str  # label of the nanopublication
    nanopub: Nanopub


def column_term(spec, value, prefixes):
    """RDF term for a cell value, as a {column: ..., as: ...} setting of the config asks for it."""
    kind = spec["as"]
    if kind == "value":  # a URL becomes an IRI, anything else a literal
        kind = "iri" if re.fullmatch(r"https?://\S+", value) else "literal"
    if kind == "iri":
        return URIRef(expand_iri(spec.get("prefix", "") + value, prefixes))
    if "datatype" in spec:
        return Literal(value, datatype=URIRef(expand_iri(spec["datatype"], prefixes)))
    return Literal(value)


def build_nanopub(row, config, labels, profile=None, use_test_server=True):
    """Build the nanopublication for one row. It is not signed yet.

    Without a profile the result has no creator: good enough for a preview,
    but it cannot be signed.
    """
    conf = NanopubConf(
        profile=profile,
        use_test_server=use_test_server,
        # creator and timestamp are written below, the way Nanodash writes them
        attribute_publication_to_profile=False,
        add_pubinfo_generated_time=False,
    )
    np = Nanopub(conf=conf)
    this = np.metadata.np_uri
    local = np.metadata.namespace  # temporary namespace, becomes the nanopub's own when it is signed
    prefixes = config["prefixes"]
    label_names = {}  # column name -> short label, for the title

    def resolve(spec):
        """RDF term for the subject or object of a statement, None if its column is empty."""
        if isinstance(spec, str):
            spec = {"node": spec}
        if "node" in spec:
            return np.metadata.assertion if spec["node"] == "@assertion" else local[spec["node"]]
        if "iri" in spec:
            return URIRef(expand_iri(spec["iri"], prefixes))
        value = row.get(spec["column"], "")
        return column_term(spec, value, prefixes) if value else None

    def add_statements(statements, graph):
        for statement in statements:
            subject = resolve(statement["subject"])
            obj = resolve(statement["object"])
            if subject is None or obj is None:
                continue  # the optional value is empty: no triple
            graph.add((subject, URIRef(expand_iri(statement["predicate"], prefixes)), obj))

            if "label" in statement and isinstance(obj, URIRef):
                spec = statement["object"]
                column = spec.get("column") if isinstance(spec, dict) else None
                label = labels.get(statement["label"], row.get(column, str(obj)), row)
                if label:
                    if column:
                        label_names[column] = label.name
                    if label.api_label:
                        np.pubinfo.add((obj, NT.hasLabelFromApi, Literal(label.api_label)))

    add_statements(config["assertion"], np.assertion)
    add_statements(config["provenance"], np.provenance)

    # --- Publication info ---
    pubinfo = config["pubinfo"]
    title = ""
    if "label" in pubinfo:
        # "Sampling from {locationEcosystem}" -> "Sampling from village biome"
        title = re.sub(
            r"\{([^{}]+)\}",
            lambda m: label_names.get(m.group(1)) or str(row.get(m.group(1), m.group(0))),
            pubinfo["label"],
        )
        np.pubinfo.add((this, RDFS.label, Literal(title)))
    if "introduces" in pubinfo:
        np.pubinfo.add((this, NPX.introduces, local[pubinfo["introduces"]]))

    np.pubinfo.add((this, DCTERMS.license, URIRef(config["license"])))

    templates = config["templates"]
    np.pubinfo.add((this, NT.wasCreatedFromTemplate, URIRef(templates["assertion"])))
    np.pubinfo.add((this, NT.wasCreatedFromProvenanceTemplate, URIRef(templates["provenance"])))
    for template in templates.get("pubinfo", []):
        np.pubinfo.add((this, NT.wasCreatedFromPubinfoTemplate, URIRef(template)))

    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    np.pubinfo.add((this, DCTERMS.created, Literal(now, datatype=XSD.dateTime)))
    if profile:
        creator = URIRef(profile.agent_id)
        np.pubinfo.add((this, DCTERMS.creator, creator))
        np.pubinfo.add((creator, FOAF.name, Literal(profile.name)))

    return Built(row[LINE], title, np)
