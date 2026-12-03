"""Credential loading, ORCID validation, and safe key handling."""

from __future__ import annotations

import json
import re
from pathlib import Path

from nanopub import Profile
from nanopub.profile import ProfileError, normalize_private_key
from pydantic import BaseModel, ConfigDict, SecretStr

_ORCID_BARE_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
_ORCID_PREFIXES = ("https://orcid.org/", "http://orcid.org/")
_PLACEHOLDER_ORCID_URI = "https://orcid.org/0000-0000-0000-0000"


class CredentialsError(ValueError):
    """Raised when signing credentials are missing, malformed, or contain placeholders."""


def orcid_checksum_ok(orcid_bare: str) -> bool:
    """Validate an ORCID iD check digit using ISO 7064 Mod 11-2."""
    digits = orcid_bare.replace("-", "")
    if len(digits) != 16 or not digits[:-1].isdigit():
        return False
    total = 0
    for ch in digits[:-1]:
        total = (total + int(ch)) * 2
    remainder = total % 11
    result = (12 - remainder) % 11
    expected = "X" if result == 10 else str(result)
    return digits[-1] == expected


def normalize_orcid(raw: str) -> str:
    """Validate and normalize an ORCID iD or agent URI to its canonical URI."""
    cleaned = raw.strip()
    if not cleaned:
        raise CredentialsError("ORCID / agent identifier cannot be empty.")
    if any(ch.isspace() for ch in cleaned):
        raise CredentialsError("ORCID / agent identifier must not contain whitespace.")

    bare: str | None = None
    for prefix in _ORCID_PREFIXES:
        if cleaned.startswith(prefix):
            bare = cleaned[len(prefix) :]
            break

    if bare is None and _ORCID_BARE_RE.match(cleaned):
        bare = cleaned

    if bare is not None:
        if not _ORCID_BARE_RE.match(bare):
            raise CredentialsError(f"Invalid ORCID format: {cleaned!r}")
        if not orcid_checksum_ok(bare):
            raise CredentialsError(f"Invalid ORCID check digit: {cleaned!r}")
        return f"https://orcid.org/{bare}"

    if cleaned.startswith(("https://", "http://")):
        return cleaned

    raise CredentialsError(
        "ORCID must be '0000-0000-0000-0000' or 'https://orcid.org/...' (or an http(s) agent URI)."
    )


def _is_placeholder_key(value: str) -> bool:
    lowered = value.strip().lower()
    return not lowered or lowered == "your-private-key" or lowered.startswith("your ")


def _is_placeholder_orcid(value: str) -> bool:
    stripped = value.strip()
    lowered = stripped.lower()
    return (
        not lowered
        or "your " in lowered
        or "such as" in lowered
        or stripped.rstrip("/") == _PLACEHOLDER_ORCID_URI
        or stripped == "0000-0000-0000-0000"
    )


def _is_placeholder_name(value: str) -> bool:
    lowered = value.strip().lower()
    return not lowered or lowered.startswith("your ")


class SigningAuth(BaseModel):
    """Validated authentication context with redacted private-key handling."""

    model_config = ConfigDict(frozen=True)

    orcid_uri: str
    name: str
    private_key: SecretStr | None = None
    is_placeholder: bool = False

    @property
    def can_sign(self) -> bool:
        """Return True if real signing credentials are loaded."""
        return self.private_key is not None and not self.is_placeholder

    def to_nanopub_profile(self) -> Profile:
        """Construct a ``nanopub.Profile`` without exposing secrets in errors."""
        if not self.can_sign or self.private_key is None:
            raise CredentialsError(
                "Real signing credentials (ORCID and RSA private key) are required to sign."
            )
        try:
            return Profile(
                agent_id=self.orcid_uri,
                name=self.name,
                private_key=self.private_key.get_secret_value(),
            )
        except ProfileError as exc:
            raise CredentialsError(
                f"Failed to initialize nanopub signing profile ({type(exc).__name__})."
            ) from None

    def __repr__(self) -> str:
        return (
            f"SigningAuth(orcid_uri={self.orcid_uri!r}, "
            f"name={self.name!r}, can_sign={self.can_sign})"
        )

    def __str__(self) -> str:
        return self.__repr__()


def load_credentials(
    path: Path | str | None,
    *,
    allow_placeholder: bool = False,
) -> SigningAuth:
    """Load credentials from JSON while enforcing safe key and placeholder handling."""
    if path is None:
        if allow_placeholder:
            return SigningAuth(
                orcid_uri=_PLACEHOLDER_ORCID_URI,
                name="Dry-Run Placeholder",
                private_key=None,
                is_placeholder=True,
            )
        raise CredentialsError("A credentials JSON file is required for signing or publishing.")

    cred_path = Path(path)
    try:
        raw_text = cred_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CredentialsError(f"Could not read credentials file '{cred_path}': {exc}") from exc

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise CredentialsError(f"Invalid JSON in credentials file '{cred_path}': {exc}") from exc

    if not isinstance(payload, dict):
        raise CredentialsError("Credentials JSON must be an object with NANOPUB_* keys.")

    required_fields = ("NANOPUB_PRIVATE_KEY", "NANOPUB_ORCID", "NANOPUB_NAME")
    missing = [field for field in required_fields if field not in payload]
    if missing:
        raise CredentialsError(
            f"Credentials file '{cred_path}' is missing required key(s): {', '.join(missing)}"
        )

    for field in required_fields:
        if not isinstance(payload[field], str):
            raise CredentialsError(f"Credential field '{field}' must be a string.")

    raw_key = payload["NANOPUB_PRIVATE_KEY"].strip()
    raw_orcid = payload["NANOPUB_ORCID"].strip()
    raw_name = payload["NANOPUB_NAME"].strip()

    key_placeholder = _is_placeholder_key(raw_key)
    orcid_placeholder = _is_placeholder_orcid(raw_orcid)
    name_placeholder = _is_placeholder_name(raw_name)

    if key_placeholder or orcid_placeholder or name_placeholder:
        if not allow_placeholder:
            raise CredentialsError(
                "Credentials contain placeholder or empty values. Populate NANOPUB_PRIVATE_KEY, "
                "NANOPUB_ORCID, and NANOPUB_NAME with real credentials before signing or publishing."
            )
        safe_orcid = _PLACEHOLDER_ORCID_URI if orcid_placeholder else normalize_orcid(raw_orcid)
        safe_name = "Dry-Run Placeholder" if name_placeholder else raw_name
        return SigningAuth(
            orcid_uri=safe_orcid,
            name=safe_name,
            private_key=None,
            is_placeholder=True,
        )

    orcid_uri = normalize_orcid(raw_orcid)
    try:
        normalized_key = normalize_private_key(raw_key)
    except ProfileError:
        raise CredentialsError(
            "Invalid RSA private key in credentials file; expected PEM, DER, or base64 key."
        ) from None

    return SigningAuth(
        orcid_uri=orcid_uri,
        name=raw_name,
        private_key=SecretStr(normalized_key),
        is_placeholder=False,
    )
