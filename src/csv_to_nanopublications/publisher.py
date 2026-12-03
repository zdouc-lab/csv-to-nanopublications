"""Safe nanopublication signing, local TriG export, test-server publishing, and live publishing."""

from __future__ import annotations

from enum import Enum
from pathlib import Path

from nanopub import Nanopub
from nanopub.definitions import NANOPUB_REGISTRY_URLS, TEST_NANOPUB_REGISTRY_URL
from pydantic import BaseModel

from csv_to_nanopublications.auth import CredentialsError, SigningAuth


class PublishMode(str, Enum):
    """Execution mode controlling network interaction."""

    DRY_RUN = "dry-run"
    TEST = "test"
    PUBLISH = "publish"


class PublishSafetyError(RuntimeError):
    """Raised when a caller attempts live publication without explicit confirmation."""


class PublishOutcome(BaseModel):
    """Result of processing a single ``Nanopub`` object."""

    mode: PublishMode
    signed: bool
    published: bool
    nanopub_uri: str | None = None
    trig_path: str | None = None
    server_url: str | None = None


def _write_trig(np: Nanopub, output_trig_path: Path) -> str:
    output_trig_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = np.serialize(format="trig")
    output_trig_path.write_text(serialized, encoding="utf-8")
    return str(output_trig_path)


def process_nanopub(
    np: Nanopub,
    *,
    auth: SigningAuth,
    mode: PublishMode = PublishMode.DRY_RUN,
    output_trig_path: Path | None = None,
    confirm_live_publish: bool = False,
) -> PublishOutcome:
    """Sign, serialize locally, or publish a nanopublication under strict safety checks."""
    if mode == PublishMode.PUBLISH and not confirm_live_publish:
        raise PublishSafetyError(
            "Refusing to publish to the live Nanopub network without confirm_live_publish=True (--confirm-live)."
        )

    if mode in (PublishMode.TEST, PublishMode.PUBLISH) and not auth.can_sign:
        raise CredentialsError(
            f"Mode '{mode.value}' requires real signing credentials (ORCID and RSA private key)."
        )

    if mode == PublishMode.DRY_RUN:
        signed = False
        if auth.can_sign:
            if not np.source_uri:
                np.sign()
            signed = True
        else:
            _ = np.is_valid

        written_path = _write_trig(np, output_trig_path) if output_trig_path is not None else None
        return PublishOutcome(
            mode=mode,
            signed=signed,
            published=False,
            nanopub_uri=np.source_uri,
            trig_path=written_path,
            server_url=None,
        )

    if mode == PublishMode.TEST:
        np.conf.use_test_server = True
        np.conf.use_server = TEST_NANOPUB_REGISTRY_URL
        if "test" not in np.conf.use_server.lower():
            raise PublishSafetyError(
                f"Test mode refused non-test server URL: {np.conf.use_server!r}"
            )
        if not np.source_uri:
            np.sign()
        written_path = _write_trig(np, output_trig_path) if output_trig_path is not None else None
        np.publish()
        return PublishOutcome(
            mode=mode,
            signed=True,
            published=True,
            nanopub_uri=np.source_uri,
            trig_path=written_path,
            server_url=np.conf.use_server,
        )

    # PublishMode.PUBLISH (explicitly confirmed above)
    np.conf.use_test_server = False
    if np.conf.use_server == TEST_NANOPUB_REGISTRY_URL:
        np.conf.use_server = NANOPUB_REGISTRY_URLS[0]
    if not np.source_uri:
        np.sign()
    written_path = _write_trig(np, output_trig_path) if output_trig_path is not None else None
    np.publish()
    return PublishOutcome(
        mode=mode,
        signed=True,
        published=True,
        nanopub_uri=np.source_uri,
        trig_path=written_path,
        server_url=np.conf.use_server,
    )
