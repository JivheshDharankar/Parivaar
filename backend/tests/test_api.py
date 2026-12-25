import base64
import importlib
import os

import pytest
from fastapi.testclient import TestClient


def make_client(monkeypatch, mock: bool, key: str | None):
    monkeypatch.setenv("SARVAM_MOCK", "1" if mock else "0")
    if key:
        monkeypatch.setenv("SARVAM_API_KEY", key)
    else:
        monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    import app.config as config
    import app.main as main

    importlib.reload(config)
    importlib.reload(main)
    return TestClient(main.app)


def test_health(monkeypatch):
    client = make_client(monkeypatch, mock=True, key=None)
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["mock_mode"] is True


def test_transcribe_mock(monkeypatch):
    client = make_client(monkeypatch, mock=True, key=None)
    resp = client.post(
        "/api/transcribe",
        files={"file": ("rec.webm", b"fake-audio-bytes", "audio/webm")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["mock"] is True
    assert body["transcript"]
    assert body["language_code"] == "hi-IN"


def test_transcribe_empty_audio(monkeypatch):
    client = make_client(monkeypatch, mock=True, key=None)
    resp = client.post(
        "/api/transcribe", files={"file": ("rec.webm", b"", "audio/webm")}
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "empty_audio"


def test_speak_mock_returns_playable_wav(monkeypatch):
    client = make_client(monkeypatch, mock=True, key=None)
    resp = client.post(
        "/api/speak", json={"text": "नमस्ते", "language_code": "hi-IN"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["mock"] is True
    raw = base64.b64decode(body["audio_base64"])
    assert raw[:4] == b"RIFF"  # valid WAV header


def test_missing_key_structured_error(monkeypatch):
    client = make_client(monkeypatch, mock=False, key=None)
    resp = client.post(
        "/api/speak", json={"text": "नमस्ते", "language_code": "hi-IN"}
    )
    assert resp.status_code == 503
    error = resp.json()["error"]
    assert error["code"] == "missing_api_key"
    assert "SARVAM_MOCK=1" in error["message"]


def test_speak_validation(monkeypatch):
    client = make_client(monkeypatch, mock=True, key=None)
    resp = client.post("/api/speak", json={"text": "", "language_code": "hi-IN"})
    assert resp.status_code == 422


def test_normalize_content_type():
    from app.sarvam_client import normalize_content_type

    assert normalize_content_type("audio/webm;codecs=opus") == "audio/webm"
    assert normalize_content_type("audio/ogg; codecs=opus") == "audio/ogg"
    assert normalize_content_type("audio/wav") == "audio/wav"
    assert normalize_content_type(None) == "audio/webm"
