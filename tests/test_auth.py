"""Tests for credential loading, ORCID validation, and secret redaction."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from Crypto.PublicKey import RSA

from csv_to_nanopublications.auth import (
    CredentialsError,
    load_credentials,
    normalize_orcid,
    orcid_checksum_ok,
)


def _generate_keys() -> tuple[str, str, str]:
    key = RSA.generate(2048)
    pkcs8_pem = key.export_key("PEM", pkcs=8).decode("utf-8")
    pkcs1_pem = key.export_key("PEM", pkcs=1).decode("utf-8")
    from nanopub.profile import normalize_private_key

    bare_b64 = normalize_private_key(pkcs8_pem)
    return pkcs8_pem, pkcs1_pem, bare_b64


def test_orcid_checksum_and_normalization() -> None:
    assert orcid_checksum_ok("0000-0001-6534-6609")
    assert orcid_checksum_ok("0000-0002-1825-0097")
    assert orcid_checksum_ok("0009-0000-3810-7813")
    assert not orcid_checksum_ok("0000-0000-0000-0000")
    assert not orcid_checksum_ok("0000-0001-6534-6600")

    assert normalize_orcid("0000-0001-6534-6609") == "https://orcid.org/0000-0001-6534-6609"
    assert (
        normalize_orcid("http://orcid.org/0000-0001-6534-6609")
        == "https://orcid.org/0000-0001-6534-6609"
    )
    assert (
        normalize_orcid("https://orcid.org/0000-0002-1825-0097 ")
        == "https://orcid.org/0000-0002-1825-0097"
    )
    with pytest.raises(CredentialsError, match="check digit"):
        normalize_orcid("0000-0001-6534-6600")
    with pytest.raises(CredentialsError, match="whitespace"):
        normalize_orcid("https://orcid.org/0000 0001")


def test_placeholder_credentials_handling() -> None:
    repo_creds = Path(__file__).resolve().parents[1] / "nanodashCredentials.json"

    auth = load_credentials(repo_creds, allow_placeholder=True)
    assert auth.is_placeholder is True
    assert auth.can_sign is False
    assert auth.orcid_uri == "https://orcid.org/0000-0000-0000-0000"

    with pytest.raises(CredentialsError, match="placeholder"):
        load_credentials(repo_creds, allow_placeholder=False)

    with pytest.raises(CredentialsError, match="required"):
        load_credentials(None, allow_placeholder=False)

    anon = load_credentials(None, allow_placeholder=True)
    assert anon.is_placeholder is True
    assert anon.can_sign is False


@pytest.mark.parametrize("key_index", [0, 1, 2])
def test_valid_rsa_key_formats_and_secret_redaction(tmp_path: Path, key_index: int) -> None:
    keys = _generate_keys()
    raw_key = keys[key_index]

    cred_file = tmp_path / "creds.json"
    cred_file.write_text(
        json.dumps(
            {
                "NANOPUB_PRIVATE_KEY": raw_key,
                "NANOPUB_ORCID": "0000-0002-1825-0097",
                "NANOPUB_NAME": "Alice Researcher",
            }
        ),
        encoding="utf-8",
    )

    auth = load_credentials(cred_file, allow_placeholder=False)
    assert auth.can_sign is True
    assert auth.orcid_uri == "https://orcid.org/0000-0002-1825-0097"
    assert raw_key not in repr(auth)
    assert raw_key not in str(auth)
    assert keys[2] not in repr(auth)

    profile = auth.to_nanopub_profile()
    assert profile.agent_id == "https://orcid.org/0000-0002-1825-0097"
    assert profile.name == "Alice Researcher"


def test_invalid_private_key_does_not_leak_input(tmp_path: Path) -> None:
    secret_garbage = "SUPER_SECRET_BOGUS_KEY_MATERIAL_12345"
    cred_file = tmp_path / "bad_creds.json"
    cred_file.write_text(
        json.dumps(
            {
                "NANOPUB_PRIVATE_KEY": secret_garbage,
                "NANOPUB_ORCID": "0000-0002-1825-0097",
                "NANOPUB_NAME": "Alice Researcher",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(CredentialsError) as exc_info:
        load_credentials(cred_file, allow_placeholder=False)
    assert secret_garbage not in str(exc_info.value)
