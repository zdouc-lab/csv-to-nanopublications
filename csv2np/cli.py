"""Command line tool: CSV rows -> nanopublications."""

import argparse
import sys
from pathlib import Path

from csv2np.builder import build_nanopub
from csv2np.config import ConfigError, load_config
from csv2np.labels import LabelError, Labels
from csv2np.network import NetworkError, find_published, record_pattern
from csv2np.publishing import CredentialsError, PublicationLog, load_profile, row_key
from csv2np.table import LINE, read_rows
from csv2np.validation import validate


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Turn each row of a CSV file into a nanopublication, as a template config (YAML) describes it. "
        "Unless --publish is given, nothing is sent anywhere, apart from looking up term labels and existing records.",
    )
    parser.add_argument("config", help="YAML config of the template")
    parser.add_argument("csv", help="CSV file with one row per nanopublication")
    parser.add_argument(
        "credentials", nargs="?", help="JSON file with your ORCID, name and private key. Without it you get unsigned previews."
    )
    parser.add_argument(
        "--publish",
        choices=["test", "live"],
        help="publish to the test server (nothing there is permanent) or to the live network (permanent!)",
    )
    parser.add_argument("--out", default="nanopubs", help="folder for the nanopublication files (default: nanopubs)")
    parser.add_argument("--log", help="publication log (default: <csv name>.published.csv next to the CSV)")
    parser.add_argument("--limit", type=int, help="only use the first N valid rows")
    parser.add_argument("--no-lookup", action="store_true", help="do not look up term labels online (terms keep their IDs)")
    parser.add_argument(
        "--no-network-check",
        action="store_true",
        help="do not ask the network which records are published already (the publication log is still used)",
    )
    parser.add_argument("--yes", action="store_true", help="do not ask before publishing to the live network")
    return parser.parse_args(argv)


def main(argv=None):
    try:
        return run(parse_args(argv))
    except (ConfigError, CredentialsError, NetworkError, OSError) as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1


def run(args):
    if args.publish and not args.credentials:
        raise CredentialsError("publishing needs the credentials file as third argument")

    # 1. Read and check
    config = load_config(args.config)
    column_names, rows = read_rows(args.csv)
    good_rows, problems = validate(column_names, rows, config)
    errors = [p for p in problems if p.level == "ERROR"]

    print(f"Template: {config['name']}")
    print(f"Rows: {len(rows)}, without errors: {len(good_rows)}")
    for problem in problems:
        print(f"  {problem}")
    if args.limit is not None:
        good_rows = good_rows[: args.limit]

    # 2. Build, and sign if there are credentials
    profile = load_profile(args.credentials) if args.credentials else None
    if profile:
        print(f"Signing as: {profile.name} ({profile.agent_id})")
    labels = Labels(lookup=not args.no_lookup)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old_file in out_dir.glob("line-*.trig"):  # files of an earlier run
        old_file.unlink()

    built_rows = []
    for row in good_rows:
        try:
            built = build_nanopub(row, config, labels, profile, use_test_server=args.publish != "live")
            if profile:
                built.nanopub.sign()
        except (LabelError, ConfigError) as e:
            errors.append(e)
            print(f"  [ERROR] line {row[LINE]}: {e}")
            continue
        path = out_dir / f"line-{row[LINE]:04d}.trig"
        path.write_text(built.nanopub.serialize(format="trig"), encoding="utf-8")
        built_rows.append((row, built))
        print(f"  line {row[LINE]}: {built.title or built.nanopub.source_uri or 'built'}  ->  {path}")

    print(f"{len(built_rows)} nanopublication(s) written to {out_dir}/ ({'signed' if profile else 'unsigned previews'})")

    # 3. Which records are on the network already?
    on_network = {} if args.no_network_check else check_network([row for row, _ in built_rows], config, args.publish)

    # 4. Publish
    if not args.publish:
        print("Nothing was published. Add --publish test (or live) to publish.")
        return 1 if errors else 0
    if errors:
        print(f"Nothing was published: fix the {len(errors)} error(s) above first.")
        return 1

    log = PublicationLog(args.log or Path(args.csv).with_suffix(".published.csv"))
    todo = []
    for row, built in built_rows:
        key = row_key(row, config)
        earlier = log.find(key, args.publish)
        if earlier:
            print(f"  line {built.line}: already published as {earlier}, skipped")
        elif row.get(config.get("id_column")) in on_network:
            print(f"  line {built.line}: already on the {args.publish} network (see above), skipped")
        else:
            todo.append((key, built))
    if not todo:
        print("Nothing new to publish.")
        return 0

    if args.publish == "live" and not args.yes:
        answer = input(f"Publish {len(todo)} nanopublication(s) to the LIVE network? This cannot be undone. [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was published.")
            return 0

    published = failed = 0
    for key, built in todo:
        earlier = log.find(key, args.publish)  # the same row twice in one CSV
        if earlier:
            print(f"  line {built.line}: same as a row published as {earlier}, skipped")
            continue
        try:
            built.nanopub.publish()
        except Exception as e:  # network trouble, a registry that refuses, ...
            failed += 1
            print(f"  [ERROR] line {built.line}: not published: {e}")
            continue
        # written right away, so that a crash later on cannot cause duplicates
        log.add(key, args.publish, built, built.nanopub.source_uri)
        published += 1
        print(f"  line {built.line}: published {built.nanopub.source_uri}")

    print(f"Published {published} to the {args.publish} {'server' if args.publish == 'test' else 'network'}, log: {log.path}")
    return 1 if failed else 0


def check_network(rows, config, publish):
    """Report the rows whose ID is on the network already, and return {ID: [nanopublication URIs]}.

    The network asked is the one that is published to, and the live one if
    nothing is published. If it cannot be asked, publishing stops, while a run
    that does not publish goes on with a warning.
    """
    id_column = config.get("id_column")
    if not id_column or not record_pattern(config):
        print("The network is not checked for existing records: the config names no id_column that is part of the assertion.")
        return {}

    registry = publish or "live"
    for row in rows:
        if not row[id_column]:
            print(f"  [WARNING] line {row[LINE]}: no '{id_column}', so the network cannot be checked for this row")
    try:
        on_network = find_published(rows, config, registry)
    except NetworkError as e:
        if publish:
            raise NetworkError(f"{e}\nNothing was published. Try again later, or publish unchecked with --no-network-check.") from e
        print(f"  [WARNING] {e}")
        return {}

    for row in rows:
        if row[id_column] in on_network:
            uris = ", ".join(on_network[row[id_column]])
            print(f"  line {row[LINE]}: '{row[id_column]}' is already on the {registry} network: {uris}")
    print(f"Already on the {registry} network: {len([r for r in rows if r[id_column] in on_network])} of {len(rows)}")
    return on_network
