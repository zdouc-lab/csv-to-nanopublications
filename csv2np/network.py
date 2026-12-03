"""Ask the nanopublication network which records are already published.

The publication log only knows what this tool published from this folder. A
record can also be on the network because somebody entered it in Nanodash, or
published the same table from another computer. So before publishing, the
network is asked for nanopublications that have the same shape as the ones the
config describes and carry the same ID (the value of the config's `id_column`).
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from csv2np.builder import column_term
from csv2np.config import expand_iri

# The router forwards to a query service of the live network that is up and running.
QUERY_SERVICES = {
    "live": "https://router.knowledgepixels.com/query/repo/full",
    "test": "https://test.query.knowledgepixels.com/repo/full",
}
CHUNK_SIZE = 40  # IDs per request, to keep the request URL short

QUERY = """prefix np: <http://www.nanopub.org/nschema#>
prefix npa: <http://purl.org/nanopub/admin/>
prefix npx: <http://purl.org/nanopub/x/>
select distinct ?value ?np where {
  values ?value { %s }
  graph ?a {
%s
  }
  graph npa:graph {
    ?np np:hasAssertion ?a ;
        npa:hasValidSignatureForPublicKeyHash ?key .
    filter not exists { ?other npx:invalidates ?np ; npa:hasValidSignatureForPublicKeyHash ?key . }
  }
}"""


class NetworkError(RuntimeError):
    """The network could not be asked."""


def record_pattern(config):
    """SPARQL pattern that matches the assertion of a nanopublication of this config, None if there is no way to tell.

    It consists of the statements that are the same for every row (the fixed
    types and the links between the nodes), plus the statement that carries
    the ID, with ?value in its place.
    """
    id_column = config.get("id_column")
    prefixes = config["prefixes"]

    def term(spec):
        if isinstance(spec, str):
            spec = {"node": spec}
        if "node" in spec:
            return "?a" if spec["node"] == "@assertion" else "?n_" + re.sub(r"\W", "_", spec["node"])
        if "iri" in spec:
            return f"<{expand_iri(spec['iri'], prefixes)}>"
        return "?value" if spec["column"] == id_column else None

    lines = []
    for statement in config["assertion"]:
        subject, obj = term(statement["subject"]), term(statement["object"])
        if subject and obj:
            lines.append(f"    {subject} <{expand_iri(statement['predicate'], prefixes)}> {obj} .")
    if not any("?value" in line for line in lines):
        return None
    return "\n".join(lines)


def find_published(rows, config, registry):
    """Which of the rows are on the network already: {ID: [nanopublication URIs]}.

    `registry` is "live" or "test". Raises NetworkError if no answer can be had.
    """
    id_column = config["id_column"]
    pattern = record_pattern(config)
    spec = next(
        s["object"] for s in config["assertion"] if isinstance(s["object"], dict) and s["object"].get("column") == id_column
    )
    # the IDs, written the way they appear in a nanopublication
    terms = {column_term(spec, row[id_column], config["prefixes"]).n3(): row[id_column] for row in rows if row[id_column]}

    found = {}
    todo = sorted(terms)
    for start in range(0, len(todo), CHUNK_SIZE):
        query = QUERY % (" ".join(todo[start : start + CHUNK_SIZE]), pattern)
        url = QUERY_SERVICES[registry] + "?" + urllib.parse.urlencode({"query": query})
        request = urllib.request.Request(url, headers={"Accept": "application/sparql-results+json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                bindings = json.load(response)["results"]["bindings"]
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
            raise NetworkError(f"could not ask the {registry} network for existing records: {e}") from e
        for binding in bindings:
            found.setdefault(binding["value"]["value"], []).append(binding["np"]["value"])
    return found
