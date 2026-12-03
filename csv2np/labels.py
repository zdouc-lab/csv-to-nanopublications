"""Display labels for the terms a row refers to.

Nanodash shows a readable name next to an ontology term ("village biome"
instead of ENVO_01000246) and uses it in the title of the nanopublication. It
gets the name from a lookup service when the form is filled in. This module
does the same for a term taken from the CSV.

In the config, a statement asks for a label with one of:

    label: {lookup: ols}       # ask the EBI Ontology Lookup Service (ENVO, MeSH, BTO, ...)
    label: {column: "..."}     # take it from another column of the same row
    label: {map: {value: "..."}}   # fixed table from cell value to label
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

OLS_URL = "https://www.ebi.ac.uk/ols4/api/terms?iri="


class LabelError(RuntimeError):
    """No label could be found for a term."""


@dataclass
class Label:
    name: str  # short name, used in the title of the nanopublication
    api_label: str | None = None  # what goes into the nanopublication as nt:hasLabelFromApi


def short_name(iri):
    """Last part of an IRI: 'http://purl.obolibrary.org/obo/ENVO_01000246' -> 'ENVO_01000246'."""
    return iri.rstrip("/#").rsplit("/", 1)[-1].rsplit("#", 1)[-1]


class Labels:
    def __init__(self, lookup=True):
        self.lookup = lookup  # False: no network requests, terms keep their short IDs
        self._cache = {}

    def get(self, label_spec, value, row):
        """Label for `value` as the config asks for it, or None if there is none."""
        if "column" in label_spec:
            text = row.get(label_spec["column"], "")
            return Label(text, text) if text else None
        if "map" in label_spec:
            text = label_spec["map"].get(value, "")
            return Label(text, text) if text else None
        if label_spec.get("lookup") == "ols":
            if not self.lookup:
                return Label(short_name(value))
            if value not in self._cache:
                self._cache[value] = self._ask_ols(value)
            return self._cache[value]
        raise LabelError(f"cannot understand the label setting {label_spec}")

    def _ask_ols(self, iri):
        url = OLS_URL + urllib.parse.quote(iri, safe="")
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                terms = json.load(response).get("_embedded", {}).get("terms", [])
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            raise LabelError(f"label lookup failed for <{iri}>: {e} (use --no-lookup to skip lookups)") from e
        if not terms:
            raise LabelError(f"<{iri}> is not known to the Ontology Lookup Service: is the ID correct?")

        # Many ontologies import the same term: prefer the one that defines it.
        term = next((t for t in terms if t.get("is_defining_ontology")), terms[0])
        name = term.get("label") or short_name(iri)
        description = (term.get("description") or [""])[0]
        return Label(name, f"{name} - {description}" if description else name)
