"""Live snapshots: input guards and provenance, without touching the network."""

import hashlib
import json

import pytest

from railintel import ingest

XML = b"<timetable station='Dortmund Hbf'/>"


class FakeResponse:
    content = XML

    def raise_for_status(self):
        pass


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setenv("DB_TIMETABLES_BASE_URL", "https://example.test/timetables/v1/")
    monkeypatch.setenv("DB_CLIENT_ID", "test-client")
    monkeypatch.setenv("DB_API_KEY", "test-secret")
    seen = []

    def fake_get(url, **kwargs):
        seen.append(url)
        return FakeResponse()

    monkeypatch.setattr(ingest.requests, "get", fake_get)
    return seen


def test_snapshot_keeps_raw_bytes_and_matching_hash(calls, tmp_path):
    path = ingest.snapshot("8000080", tmp_path)
    assert calls == ["https://example.test/timetables/v1/fchg/8000080"]
    assert path.read_bytes() == XML
    manifest = json.loads(path.with_suffix(".json").read_text())
    assert manifest["station_eva"] == "8000080"
    assert manifest["sha256"] == hashlib.sha256(XML).hexdigest()


def test_manifest_never_contains_credentials(calls, tmp_path):
    text = ingest.snapshot("8000080", tmp_path).with_suffix(".json").read_text()
    assert "test-client" not in text
    assert "test-secret" not in text


@pytest.mark.parametrize("eva", ["", "../etc", "80000a"])
def test_non_numeric_station_is_rejected_before_any_request(calls, tmp_path, eva):
    with pytest.raises(ValueError, match="numeric"):
        ingest.snapshot(eva, tmp_path)
    assert calls == []


def test_plain_http_is_rejected_before_credentials_are_sent(calls, tmp_path, monkeypatch):
    monkeypatch.setenv("DB_TIMETABLES_BASE_URL", "http://example.test")
    with pytest.raises(ValueError, match="HTTPS"):
        ingest.snapshot("8000080", tmp_path)
    assert calls == []
