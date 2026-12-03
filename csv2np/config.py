"""Read the YAML config of a template and check that it is consistent."""

import yaml

REQUIRED_KEYS = ("name", "templates", "license", "columns", "assertion")
DEFAULTS = {"prefixes": {}, "nodes": [], "derived": [], "provenance": [], "pubinfo": {}}


class ConfigError(ValueError):
    """The config file is incomplete or contradicts itself."""


def expand_iri(name, prefixes):
    """'rdfs:label' -> 'http://www.w3.org/2000/01/rdf-schema#label'. Full IRIs are returned as they are."""
    if name.startswith(("http://", "https://")):
        return name
    prefix, _, local_part = name.partition(":")
    if prefix not in prefixes:
        raise ConfigError(f"unknown prefix '{prefix}:' in '{name}' (add it under 'prefixes')")
    return prefixes[prefix] + local_part


def load_config(path):
    with open(path, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    if not isinstance(config, dict):
        raise ConfigError(f"{path} is not a YAML mapping")

    missing = [key for key in REQUIRED_KEYS if key not in config]
    if missing:
        raise ConfigError(f"{path} lacks: {', '.join(missing)}")
    for key, default in DEFAULTS.items():
        if config.get(key) is None:
            config[key] = default

    _check(config)
    return config


def _check(config):
    """Find mistakes in the config before any row is touched."""
    prefixes = config["prefixes"]
    nodes = set(config["nodes"])
    columns = {col["name"] for col in config["columns"]}
    columns |= {derived["name"] for derived in config["derived"]}

    id_column = config.get("id_column")
    if id_column and id_column not in columns:
        raise ConfigError(f"id_column '{id_column}' is not listed under 'columns'")

    for part in ("assertion", "provenance"):
        for statement in config[part]:
            where = f"{part} statement {statement}"
            for key in ("subject", "predicate", "object"):
                if key not in statement:
                    raise ConfigError(f"{where} has no {key}")
            expand_iri(statement["predicate"], prefixes)

            for spec in (statement["subject"], statement["object"]):
                if isinstance(spec, str):
                    spec = {"node": spec}
                if "node" in spec:
                    if spec["node"] != "@assertion" and spec["node"] not in nodes:
                        raise ConfigError(f"{where}: unknown node '{spec['node']}' (add it under 'nodes')")
                elif "iri" in spec:
                    expand_iri(spec["iri"], prefixes)
                elif "column" in spec:
                    if spec["column"] not in columns:
                        raise ConfigError(f"{where}: unknown column '{spec['column']}' (add it under 'columns')")
                    if spec.get("as") not in ("iri", "literal", "value"):
                        raise ConfigError(f"{where}: 'as' must be iri, literal or value")
                    if "datatype" in spec:
                        expand_iri(spec["datatype"], prefixes)
                else:
                    raise ConfigError(f"{where}: cannot understand {spec}")

    introduces = config["pubinfo"].get("introduces")
    if introduces and introduces not in nodes:
        raise ConfigError(f"pubinfo introduces '{introduces}', which is not listed under 'nodes'")
