"""Tests for Day 3 Mayura translation service, migration, and routes."""

import importlib
import json
import sqlite3

import httpx
from fastapi.testclient import TestClient


def make_client(monkeypatch, tmp_path, *, mock: bool = True, key: str | None = None):
    db_path = tmp_path / "translate_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SARVAM_MOCK", "1" if mock else "0")
    if key:
        monkeypatch.setenv("SARVAM_API_KEY", key)
    else:
        monkeypatch.delenv("SARVAM_API_KEY", raising=False)

    import app.config as config
    import app.main as main

    importlib.reload(config)
    importlib.reload(main)
    return TestClient(main.app), db_path


def test_mock_translate_demo_sentences(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)

    cases = [
        (
            "मम्मी ने कहा है कि रविवार को घर पर पूजा है, तुम समय पर आ जाना",
            "hi-IN",
            "en-IN",
            "puja",
        ),
        (
            "आई म्हणाली की उद्या सकाळी लवकर फोन कर",
            "mr-IN",
            "en-IN",
            "call",
        ),
        (
            "I will reach home by Sunday evening, don't worry",
            "en-IN",
            "mr-IN",
            "रविवार",
        ),
        (
            "Please take your medicine after dinner",
            "en-IN",
            "hi-IN",
            "दवाई",
        ),
    ]
    for text, src, tgt, expected_word in cases:
        resp = client.post(
            "/api/translate",
            json={"text": text, "source_language": src, "target_language": tgt},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["source_language"] == src
        assert body["target_language"] == tgt
        assert body["mock"] is True
        assert expected_word.lower() in body["translated_text"].lower()


def test_translate_validation_rejects_bad_inputs(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    called = {"n": 0}

    async def fail_if_called(self, url, **kwargs):
        called["n"] += 1
        raise AssertionError("API should not be called on invalid input")

    monkeypatch.setattr(httpx.AsyncClient, "post", fail_if_called)

    # >1,000 chars
    r1 = client.post(
        "/api/translate",
        json={"text": "a" * 1001, "source_language": "en-IN", "target_language": "hi-IN"},
    )
    assert r1.status_code == 400
    assert r1.json()["error"]["code"] == "translate_too_long"

    # Same language
    r2 = client.post(
        "/api/translate",
        json={"text": "नमस्ते", "source_language": "hi-IN", "target_language": "hi-IN"},
    )
    assert r2.status_code == 400
    assert r2.json()["error"]["code"] == "translate_same_language"

    # Unsupported language
    r3 = client.post(
        "/api/translate",
        json={"text": "bonjour", "source_language": "fr-FR", "target_language": "en-IN"},
    )
    assert r3.status_code == 400
    assert r3.json()["error"]["code"] == "translate_unsupported_language"

    # Empty text
    r4 = client.post(
        "/api/translate",
        json={"text": "   ", "source_language": "hi-IN", "target_language": "en-IN"},
    )
    assert r4.status_code == 400
    assert r4.json()["error"]["code"] == "translate_empty_input"

    assert called["n"] == 0


def test_translate_api_failure_returns_structured_error(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")

    async def fake_post(self, url, **kwargs):
        return httpx.Response(500, text="server error")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/translate",
        json={"text": "नमस्ते", "source_language": "hi-IN", "target_language": "en-IN"},
    )
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "translate_failed"


def test_translate_empty_api_response_rejected(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")

    async def fake_post(self, url, **kwargs):
        return httpx.Response(200, json={"translated_text": ""})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/translate",
        json={"text": "नमस्ते", "source_language": "hi-IN", "target_language": "en-IN"},
    )
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "translate_empty"


def test_translate_payload_uses_only_required_mayura_fields(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    captured = {}

    async def fake_post(self, url, **kwargs):
        captured["url"] = url
        captured["json"] = kwargs.get("json")
        return httpx.Response(200, json={"translated_text": "Hello"})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/translate",
        json={"text": "नमस्ते", "source_language": "hi-IN", "target_language": "en-IN"},
    )
    assert resp.status_code == 200
    assert captured["url"] == "https://api.sarvam.ai/translate"
    assert captured["json"] == {
        "input": "नमस्ते",
        "source_language_code": "hi-IN",
        "target_language_code": "en-IN",
        "model": "mayura:v1",
        "mode": "modern-colloquial",
        "speaker_gender": "Male",
    }
    for forbidden in ("output_script", "numerals_format"):
        assert forbidden not in captured["json"]


def test_intent_send_message_stores_translation(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)
    resp = client.post(
        "/api/intent",
        json={"text": "Papa ko bolo main kal aa raha hoon", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    msg_id = resp.json()["created"]["id"]
    messages = client.get("/api/messages").json()
    created = next(m for m in messages if m["id"] == msg_id)
    assert created["translated_text"] == "I am coming tomorrow."
    assert created["translated_from"] == "hi-IN"


def test_intent_send_message_survives_translation_failure(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")

    async def fake_post(self, url, **kwargs):
        if url.endswith("/v2/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "intent": "send_message",
                                        "person_name": "Papa",
                                        "task": None,
                                        "remind_at_iso": None,
                                        "message_text": "मैं कल आ रहा हूँ",
                                        "reply_text": "ठीक है, संदेश जोड़ दिया है।",
                                        "needs_clarification": False,
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        # /translate fails
        return httpx.Response(500, text="translate down")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Papa ko bolo main kal aa raha hoon", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    msg_id = resp.json()["created"]["id"]
    messages = client.get("/api/messages").json()
    created = next(m for m in messages if m["id"] == msg_id)
    assert created["body"] == "मैं कल आ रहा हूँ"
    assert created["translated_text"] is None
    assert created["translated_from"] is None


def test_translate_existing_message_is_idempotent(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)
    msg = client.post(
        "/api/messages",
        json={
            "person_id": 1,
            "body": "मम्मी ने कहा है कि रविवार को घर पर पूजा है, तुम समय पर आ जाना",
            "language": "hi-IN",
            "direction": "in",
        },
    ).json()
    # POST /api/messages now auto-translates via Mayura; /translate remains idempotent.
    assert msg["translated_text"] == "Mom said there is a puja at home on Sunday, please come on time."
    assert msg["translated_from"] == "hi-IN"

    r1 = client.post(f"/api/messages/{msg['id']}/translate")
    assert r1.status_code == 200
    first = r1.json()
    assert "puja" in first["translated_text"].lower()
    assert first["translated_from"] == "hi-IN"

    # Calling again is idempotent
    r2 = client.post(f"/api/messages/{msg['id']}/translate")
    assert r2.status_code == 200
    assert r2.json()["translated_text"] == first["translated_text"]


def test_additive_migration_preserves_existing_sqlite_rows(monkeypatch, tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE family_members (id INTEGER PRIMARY KEY, name VARCHAR(80), relation VARCHAR(40), language VARCHAR(10), last_talked_at DATETIME, created_at DATETIME)"
    )
    conn.execute(
        "INSERT INTO family_members (id, name, relation, language, created_at) VALUES (1, 'Mummy', 'Mother', 'hi-IN', '2026-12-25T00:00:00+00:00')"
    )
    conn.execute(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY, person_id INTEGER, body TEXT, language VARCHAR(10), direction VARCHAR(3), created_at DATETIME)"
    )
    conn.execute(
        "INSERT INTO messages (id, person_id, body, language, direction, created_at) VALUES (1, 1, 'नमस्ते बेटा', 'hi-IN', 'in', '2026-12-25T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SARVAM_MOCK", "1")
    import app.config as config
    import app.main as main

    importlib.reload(config)
    importlib.reload(main)
    client = TestClient(main.app)

    msgs = client.get("/api/messages").json()
    assert len(msgs) == 1
    assert msgs[0]["body"] == "नमस्ते बेटा"
    assert msgs[0]["translated_text"] is None
    assert msgs[0]["translated_from"] is None


def test_intent_send_message_translates_in_background_without_blocking(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    order: list[str] = []

    async def fake_post(self, url, **kwargs):
        if url.endswith("/v2/chat/completions"):
            order.append("intent")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "intent": "send_message",
                                        "person_name": "Papa",
                                        "task": None,
                                        "remind_at_iso": None,
                                        "message_text": "मैं कल आ रहा हूँ",
                                        "reply_text": "ठीक है, संदेश जोड़ दिया है।",
                                        "needs_clarification": False,
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        order.append("translate")
        return httpx.Response(200, json={"translated_text": "I am coming tomorrow."})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Papa ko bolo main kal aa raha hoon", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"]["type"] == "message"
    assert order == ["intent", "translate"]
    msgs = client.get("/api/messages").json()
    created = next(m for m in msgs if m["id"] == body["created"]["id"])
    assert created["translated_text"] == "I am coming tomorrow."
    assert created["translated_from"] == "hi-IN"
