"""Tests for publisher safety gates, dry-run TriG export, mocked publishing, and manifests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from Crypto.PublicKey import RSA
from nanopub.definitions import NANOPUB_REGISTRY_URLS, TEST_NANOPUB_REGISTRY_URL
from nanopub.profile import normalize_private_key
from pydantic import SecretStr
from rdflib import Dataset

from csv_to_nanopublications.auth import CredentialsError, SigningAuth
from csv_to_nanopublications.pipeline import run_pipeline
from csv_to_nanopublications.publisher import PublishMode, PublishSafetyError

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_signing_auth() -> SigningAuth:
    pem = RSA.generate(2048).export_key("PEM", pkcs=8).decode("utf-8")
    return SigningAuth(
        orcid_uri="https://orcid.org/0000-0002-1825-0097",
        name="Test Signer",
        private_key=SecretStr(normalize_private_key(pem)),
        is_placeholder=False,
    )


def test_dry_run_unsigned_export_writes_valid_trig_and_manifests(tmp_path: Path) -> None:
    out_dir = tmp_path / "dry_unsigned"
    report = run_pipeline(
        REPO_ROOT / "declareCollectionSample.yaml",
        REPO_ROOT / "exampleSample.csv",
        credentials_path=REPO_ROOT / "nanodashCredentials.json",
        mode=PublishMode.DRY_RUN,
        output_dir=out_dir,
    )

    assert report.succeeded_rows == 1
    assert report.failed_rows == 0
    assert report.results[0].status == "exported_unsigned"
    assert report.results[0].trig_path is not None

    trig_file = Path(report.results[0].trig_path)
    assert trig_file.is_file()
    ds = Dataset()
    ds.parse(trig_file, format="trig")
    non_empty_graphs = [g for g in ds.graphs() if len(g) > 0]
    assert len(non_empty_graphs) == 4
    assert (out_dir / "batch_manifest.jsonl").is_file()
    assert (out_dir / "batch_manifest.csv").is_file()


def test_dry_run_signed_export_verifies_trusty_and_signature(tmp_path: Path) -> None:
    out_dir = tmp_path / "dry_signed"
    auth = _make_signing_auth()
    report = run_pipeline(
        REPO_ROOT / "declareCollectionSample.yaml",
        REPO_ROOT / "exampleSample.csv",
        auth=auth,
        mode=PublishMode.DRY_RUN,
        output_dir=out_dir,
    )

    assert report.succeeded_rows == 1
    assert report.results[0].status == "exported_signed"
    uri = report.results[0].nanopub_uri
    assert uri is not None and uri.startswith("https://w3id.org/np/RA")

    from nanopub import Nanopub

    loaded = Nanopub(rdf=Path(report.results[0].trig_path))
    assert loaded.has_valid_trusty
    assert loaded.has_valid_signature


def test_mocked_test_server_publish(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[str] = []

    def fake_publish_graph(g: Dataset, use_server: str = "") -> bool:
        calls.append(use_server)
        return True

    monkeypatch.setattr("nanopub.nanopub.publish_graph", fake_publish_graph)

    auth = _make_signing_auth()
    report = run_pipeline(
        REPO_ROOT / "declareCollectionSample.yaml",
        REPO_ROOT / "exampleSample.csv",
        auth=auth,
        mode=PublishMode.TEST,
        output_dir=tmp_path / "test_out",
    )

    assert calls == [TEST_NANOPUB_REGISTRY_URL]
    assert report.succeeded_rows == 1
    assert report.results[0].status == "published_test"
    assert report.results[0].nanopub_uri is not None


def test_live_publish_safety_gate_and_manifest_dedup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    with pytest.raises(PublishSafetyError, match="--confirm-live"):
        run_pipeline(
            REPO_ROOT / "declareCollectionSample.yaml",
            REPO_ROOT / "exampleSample.csv",
            auth=_make_signing_auth(),
            mode=PublishMode.PUBLISH,
            confirm_live_publish=False,
        )

    with pytest.raises(CredentialsError, match="placeholder"):
        run_pipeline(
            REPO_ROOT / "declareCollectionSample.yaml",
            REPO_ROOT / "exampleSample.csv",
            credentials_path=REPO_ROOT / "nanodashCredentials.json",
            mode=PublishMode.PUBLISH,
            confirm_live_publish=True,
        )

    calls: list[str] = []

    def fake_publish_graph(g: Dataset, use_server: str = "") -> bool:
        calls.append(use_server)
        return True

    monkeypatch.setattr("nanopub.nanopub.publish_graph", fake_publish_graph)

    manifest = tmp_path / "live_manifest.jsonl"
    auth = _make_signing_auth()

    first = run_pipeline(
        REPO_ROOT / "declareCollectionSample.yaml",
        REPO_ROOT / "exampleSample.csv",
        auth=auth,
        mode=PublishMode.PUBLISH,
        manifest_path=manifest,
        confirm_live_publish=True,
    )
    assert calls == [NANOPUB_REGISTRY_URLS[0]]
    assert first.succeeded_rows == 1
    assert first.results[0].status == "published_live"

    # Second run skips already-published row via manifest deduplication
    second = run_pipeline(
        REPO_ROOT / "declareCollectionSample.yaml",
        REPO_ROOT / "exampleSample.csv",
        auth=auth,
        mode=PublishMode.PUBLISH,
        manifest_path=manifest,
        confirm_live_publish=True,
    )
    assert len(calls) == 1
    assert second.skipped_rows == 1
    assert second.results[0].status == "skipped_already_published"
    assert len(manifest.read_text(encoding="utf-8").splitlines()) == 1
    assert json.loads(manifest.read_text(encoding="utf-8").splitlines()[0])["status"] == "published_live"
