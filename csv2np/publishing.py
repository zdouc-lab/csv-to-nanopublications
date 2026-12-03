"""Credentials, and the log of what has been published."""

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from nanopub import Profile
from nanopub.profile import ProfileError

from csv2np.table import LINE
from csv2np.validation import check_orcid

KEY_FIELDS = ("NANOPUB_PRIVATE_KEY", "NANOPUB_ORCID", "NANOPUB_NAME")
LOG_COLUMNS = ("row_key", "line", "registry", "nanopub", "published", "title")


class CredentialsError(ValueError):
    """The credentials file cannot be used to sign."""


def load_profile(path):
    """Read the credentials file (JSON) into a signing profile.

    NANOPUB_PRIVATE_KEY is the RSA private key itself (PEM text or the bare
    base64 that nanopub tools store), or the path of a file that holds it.
    """
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise CredentialsError(f"cannot read {path}: {e}") from e

    missing = [field for field in KEY_FIELDS if not str(data.get(field, "")).strip()]
    if missing:
        raise CredentialsError(f"{path} lacks: {', '.join(missing)}")

    orcid, error = check_orcid(data["NANOPUB_ORCID"].strip())
    if error:
        raise CredentialsError(f"NANOPUB_ORCID in {path}: {error}")

    key = data["NANOPUB_PRIVATE_KEY"].strip()
    if "\n" not in key and len(key) < 500 and Path(key).expanduser().is_file():
        key = Path(key).expanduser().read_text(encoding="utf-8")
    try:
        return Profile(agent_id=orcid, name=data["NANOPUB_NAME"].strip(), private_key=key)
    except ProfileError as e:
        raise CredentialsError(f"NANOPUB_PRIVATE_KEY in {path} is not a usable RSA private key") from e


def row_key(row, config):
    """What identifies a row in the publication log.

    The row's ID (the value of the config's `id_column`) if it has one,
    otherwise a fingerprint of the row's values: an unchanged row is then
    recognized when the tool runs again, while an edited row counts as a new one.
    """
    id_column = config.get("id_column")
    if id_column and row[id_column]:
        return row[id_column]
    values = [f"{name}={value}" for name, value in sorted(row.items()) if name != LINE]
    return hashlib.sha256("\n".join(values).encode()).hexdigest()[:16]


class PublicationLog:
    """A CSV file with one line per published nanopublication.

    It is what keeps a second run from publishing the same rows again, so keep
    it next to the data (and under version control).
    """

    def __init__(self, path):
        self.path = Path(path)
        self._published = {}  # (row key, registry) -> nanopub URI
        if self.path.exists():
            with open(self.path, encoding="utf-8", newline="") as f:
                for entry in csv.DictReader(f):
                    self._published[(entry["row_key"], entry["registry"])] = entry["nanopub"]

    def find(self, key, registry):
        """URI of the nanopublication published for this row on this registry, if any."""
        return self._published.get((key, registry))

    def add(self, key, registry, built, uri):
        is_new = not self.path.exists()
        with open(self.path, "a", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            if is_new:
                writer.writerow(LOG_COLUMNS)
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            writer.writerow([key, built.line, registry, uri, now, built.title])
        self._published[(key, registry)] = uri
