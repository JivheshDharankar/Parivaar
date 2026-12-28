"""Tests for POST /api/intent (Sarvam 105B structured intent understanding)."""

from datetime import datetime, timedelta, timezone
import importlib
import json

import httpx
from fastapi.testclient import TestClient


def make_client(monkeypatch, tmp_path, *, mock: bool = True, key: str | None = None):
    db_path = tmp_path / "intent_test.db"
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
    return TestClient(main.app), main


def test_demo_hindi_reminder_creates_row(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy ko kal subah 9 baje dawai yaad dilana", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "create_reminder"
    assert body["person_name"] == "Mummy"
    assert body["needs_clarification"] is False
    assert body["created"]["type"] == "reminder"
    assert body["mock"] is True
    assert "+05:30" in body["remind_at_iso"]
    assert "T09:00:00+05:30" in body["remind_at_iso"]
    assert body["reply_text"]

    reminders = client.get("/api/reminders").json()
    assert len(reminders) == 1
    assert reminders[0]["id"] == body["created"]["id"]


def test_demo_marathi_reminder_creates_row(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)
    resp = client.post(
        "/api/intent",
        json={"text": "उद्या सकाळी ९ वाजता आईला औषधाची आठवण कर", "language": "mr-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "create_reminder"
    assert body["person_name"] == "Mummy"
    assert body["needs_clarification"] is False
    assert body["created"]["type"] == "reminder"
    assert "T09:00:00+05:30" in body["remind_at_iso"]
    assert "ठीक आहे" in body["reply_text"]


def test_demo_send_message_to_papa(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)
    resp = client.post(
        "/api/intent",
        json={"text": "Papa ko bolo main kal aa raha hoon", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "send_message"
    assert body["person_name"] == "Papa"
    assert body["needs_clarification"] is False
    assert body["created"]["type"] == "message"
    assert body["message_text"]

    messages = client.get("/api/messages").json()
    assert len(messages) == 1
    assert messages[0]["body"] == body["message_text"]


def test_demo_ask_last_called_uses_real_db_data(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)
    # Default seeded Mummy last_talked_at is 3 days ago
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy se last kab baat hui thi?", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "ask_last_called"
    assert body["person_name"] == "Mummy"
    assert body["created"] is None
    assert "3 दिन पहले" in body["reply_text"]


def test_demo_clarification_missing_time_creates_nothing(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=True)
    resp = client.post(
        "/api/intent",
        json={"text": "Kal dawai yaad dilana", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "create_reminder"
    assert body["needs_clarification"] is True
    assert body["created"] is None
    assert body["reply_text"]
    assert client.get("/api/reminders").json() == []


def test_past_reminder_time_rejected(monkeypatch, tmp_path):
    client, main = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    past_iso = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()

    async def fake_post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "create_reminder",
                                    "person_name": "Mummy",
                                    "task": "दवाई लेना",
                                    "remind_at_iso": past_iso,
                                    "message_text": None,
                                    "reply_text": "लगा दिया",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy ko subah dawai yaad dilana", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["needs_clarification"] is True
    assert body["created"] is None
    assert client.get("/api/reminders").json() == []


def test_unknown_person_not_invented(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")

    async def fake_post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "send_message",
                                    "person_name": "Imaginary Uncle",
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": "नमस्ते",
                                    "reply_text": "किसे भेजना है?",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Imaginary Uncle ko namaste bolo", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["person_name"] is None
    assert body["needs_clarification"] is True
    assert body["created"] is None
    assert "किसके लिए सेव करना है" in body["reply_text"]
    assert "Mummy" in body["reply_text"]
    assert client.get("/api/messages").json() == []


def test_mock_dadi_not_confused_with_papa_substring():
    from app.sarvam_client import _pick_existing_person

    family = ["Mummy", "Papa", "Dadi", "Jivhesh"]
    assert _pick_existing_person("dadi ko bolo aapki tabiyat kaisi hai", family) == "Dadi"
    assert _pick_existing_person("kal raat 10 baje dadi ki walk yaad dilana", family) == "Dadi"
    assert _pick_existing_person("dad ko call karna", family) == "Papa"


def test_invalid_model_json_returns_structured_error(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")

    async def fake_post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "not valid json {"}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy ko dawai yaad dilana", "language": "hi-IN"},
    )
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "intent_invalid_response"


def test_intent_timeout_returns_structured_error(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")

    async def fake_post(self, url, **kwargs):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy ko dawai yaad dilana", "language": "hi-IN"},
    )
    assert resp.status_code == 504
    assert resp.json()["error"]["code"] == "intent_timeout"


def test_payload_sets_reasoning_effort_null_and_max_tokens_1024(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    captured = {}

    async def fake_post(self, url, **kwargs):
        captured["json"] = kwargs.get("json")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "ask_last_called",
                                    "person_name": "Mummy",
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": "checking",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy se last kab baat hui thi?", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    assert "reasoning_effort" in captured["json"]
    assert captured["json"]["reasoning_effort"] is None
    assert captured["json"]["max_tokens"] == 1024


def test_invalid_json_then_valid_on_retry_succeeds(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    calls = {"n": 0}

    async def fake_post(self, url, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "{broken"}}]}
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "ask_last_called",
                                    "person_name": "Mummy",
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": "checking",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy se last kab baat hui thi?", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    assert calls["n"] == 2
    assert resp.json()["intent"] == "ask_last_called"
    assert resp.json()["person_name"] == "Mummy"


def test_invalid_json_twice_returns_502(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    calls = {"n": 0}

    async def fake_post(self, url, **kwargs):
        calls["n"] += 1
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{still broken"}}]}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Mummy se last kab baat hui thi?", "language": "hi-IN"},
    )
    assert resp.status_code == 502
    assert calls["n"] == 2
    assert resp.json()["error"]["code"] == "intent_invalid_response"


def test_tomorrow_word_with_today_date_shifts_to_tomorrow(monkeypatch, tmp_path):
    client, main = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    fixed_now = datetime(2026, 12, 26, 12, 11, 0, tzinfo=main.IST)
    monkeypatch.setattr(main, "now_ist", lambda: fixed_now)

    async def fake_post(self, url, **kwargs):
        # Simulate model mistakenly returning today's 09:00 IST despite "कल"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "create_reminder",
                                    "person_name": "Mummy",
                                    "task": "दवाई याद दिलाना",
                                    "remind_at_iso": "2026-12-26T09:00:00+05:30",
                                    "message_text": None,
                                    "reply_text": "ठीक है, कल सुबह 9 बजे याद दिला दूँगी।",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "कल सुबह 9 बजे दवाई याद दिलाना", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["needs_clarification"] is False
    assert body["remind_at_iso"] == "2026-12-27T09:00:00+05:30"
    assert body["created"]["type"] == "reminder"


def test_system_prompt_includes_explicit_dates_and_no_echo_rule():
    from app.sarvam_client import IST, build_intent_system_prompt

    now = datetime(2026, 12, 26, 12, 11, 0, tzinfo=IST)
    prompt = build_intent_system_prompt(now, ["Mummy", "Papa", "Dadi"])
    assert "2026-12-26" in prompt
    assert "2026-12-27" in prompt
    assert "2026-12-28" in prompt
    assert "NEVER repeat or echo" in prompt
    assert "warm, caring family member" in prompt
    assert "2-3 short sentences" in prompt
    assert "advertisement" in prompt
    assert "MALE" in prompt
    assert "NEVER feminine" in prompt
    assert "कर दूँगी" in prompt
    assert "देते" in prompt
    assert "आज कोणाला कॉल करायचा आहे?" in prompt
    assert "Aaj kise call karna hai?" in prompt
    assert "Who should I call today?" in prompt
    assert "Mummy se last kab baat hui?" in prompt
    assert "ALWAYS ask_last_called, NEVER general_question" in prompt
    assert "REPLY LANGUAGE RULE (NO EXCEPTIONS)" in prompt
    assert "English input -> English reply" in prompt


def test_echo_guard_retries_then_uses_warm_fallback(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    calls = {"n": 0}
    user_text = "माझी बस चुकली, उशीर झाला"

    async def fake_post(self, url, **kwargs):
        calls["n"] += 1
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "general_question",
                                    "person_name": None,
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": user_text,
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": user_text, "language": "mr-IN"},
    )
    assert resp.status_code == 200
    assert calls["n"] == 2  # initial + 1 retry
    body = resp.json()
    assert body["reply_text"] != user_text
    assert "काळजी करू नका" in body["reply_text"]


def test_echo_guard_uses_retry_if_warm(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    calls = {"n": 0}
    user_text = "माझी बस चुकली, उशीर झाला"

    async def fake_post(self, url, **kwargs):
        calls["n"] += 1
        reply = (
            user_text
            if calls["n"] == 1
            else "अरेरे, बस चुकली का? काळजी करू नका, घरी कळवून ठेवा."
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "general_question",
                                    "person_name": None,
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": reply,
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": user_text, "language": "mr-IN"},
    )
    assert resp.status_code == 200
    assert calls["n"] == 2
    assert "अरेरे" in resp.json()["reply_text"]


def test_ask_last_called_no_person_recommends_oldest_excluding_self(monkeypatch, tmp_path):
    client, main_mod = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    from app.db import FamilyMember

    now = datetime.now(timezone.utc)
    with main_mod.app.state.database.session() as session:
        members = session.query(FamilyMember).all()
        for m in members:
            if m.name == "Mummy":
                m.last_talked_at = now - timedelta(days=1)
            elif m.name == "Papa":
                m.last_talked_at = now - timedelta(days=2)
            elif m.name == "Dadi":
                m.last_talked_at = now - timedelta(days=7)
            elif m.name == "Jivhesh":
                m.last_talked_at = now - timedelta(days=30)  # oldest overall, must be excluded
        session.commit()

    async def fake_post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "ask_last_called",
                                    "person_name": None,
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": "आज कोणाला कॉल करायचा आहे?",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "आज कोणाला कॉल करायचा आहे?", "language": "mr-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "ask_last_called"
    assert body["person_name"] == "Dadi"
    assert body["needs_clarification"] is False
    assert "Dadi" in body["reply_text"]
    assert "Jivhesh" not in body["reply_text"]
    assert body["reply_text"].strip() != "आज कोणाला कॉल करायचा आहे?"
    assert body["created"] is None


def test_ask_last_called_named_person_answers_from_db_never_model(monkeypatch, tmp_path):
    client, main_mod = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    from app.db import FamilyMember

    now = datetime.now(timezone.utc)
    with main_mod.app.state.database.session() as session:
        mummy = session.query(FamilyMember).filter_by(name="Mummy").first()
        mummy.last_talked_at = now - timedelta(days=3)
        session.commit()

    user_text = "Mummy se last kab baat hui?"

    async def fake_post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "ask_last_called",
                                    "person_name": "Mummy",
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": user_text,
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": user_text, "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "ask_last_called"
    assert body["person_name"] == "Mummy"
    assert "Mummy" in body["reply_text"]
    assert "3" in body["reply_text"]
    assert body["reply_text"].strip() != user_text
    assert body["created"] is None


def test_ask_last_called_echo_impossible_even_without_other_members(monkeypatch, tmp_path):
    client, main_mod = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    from app.db import FamilyMember

    with main_mod.app.state.database.session() as session:
        session.query(FamilyMember).filter(FamilyMember.name != "Jivhesh").delete()
        session.commit()

    user_text = "Who should I call today?"

    async def fake_post(self, url, **kwargs):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "ask_last_called",
                                    "person_name": None,
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": user_text,
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": user_text, "language": "en-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["reply_text"].strip() != user_text
    assert body["needs_clarification"] is True
    assert body["created"] is None


def test_empty_reply_retries_then_uses_clarification_fallback(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    calls = {"n": 0}

    async def fake_post(self, url, **kwargs):
        calls["n"] += 1
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "create_reminder",
                                    "person_name": None,
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": "   ",
                                    "needs_clarification": True,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Kal yaad dilana", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert calls["n"] == 2
    assert body["reply_text"] == "थोड़ा स्पष्ट बताइए, क्या और कब याद दिलाना है?"
    assert body["needs_clarification"] is True
    assert body["created"] is None


def test_empty_reply_uses_retry_when_second_attempt_non_empty(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path, mock=False, key="test-key")
    calls = {"n": 0}

    async def fake_post(self, url, **kwargs):
        calls["n"] += 1
        reply = "" if calls["n"] == 1 else "कल कितने बजे और क्या याद दिलाना है?"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "create_reminder",
                                    "person_name": None,
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": reply,
                                    "needs_clarification": True,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/intent",
        json={"text": "Kal yaad dilana", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    assert calls["n"] == 2
    assert resp.json()["reply_text"] == "कल कितने बजे और क्या याद दिलाना है?"
