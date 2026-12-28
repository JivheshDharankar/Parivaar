"""Comprehensive regression tests for deterministic intent guards & formal translate retry."""

from datetime import date, datetime, timedelta, timezone
import importlib
import json

import httpx
from fastapi.testclient import TestClient

from app.intent_guards import (
    IST,
    detect_unknown_person,
    has_multiple_tasks,
    is_negated,
    looks_like_confirmation,
    resolve_ist_date,
    resolve_reply_lang,
)


def make_client(monkeypatch, tmp_path, *, mock: bool = False, key: str = "test-key"):
    db_path = tmp_path / "guards_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SARVAM_MOCK", "1" if mock else "0")
    monkeypatch.setenv("SARVAM_API_KEY", key)
    monkeypatch.setenv("PARIVAAR_SEED_DEMO", "0")

    import app.config as config
    import app.main as main

    importlib.reload(config)
    importlib.reload(main)
    return TestClient(main.app), main


# ---------------------- IST Date Resolver ----------------------


def test_weekday_resolution_from_monday():
    # Monday, 28 Dec 2026 14:00 IST
    mon = datetime(2026, 12, 28, 14, 0, 0, tzinfo=IST)
    assert resolve_ist_date("Remind me on Thursday at 9 am", mon) == date(2026, 12, 31)
    assert resolve_ist_date("गुरुवार को दवाई याद दिलाना", mon) == date(2026, 12, 31)
    assert resolve_ist_date("गुरुवारी सकाळी ९ वाजता आठवण कर", mon) == date(2026, 12, 31)
    assert resolve_ist_date("Friday morning yoga", mon) == date(2027, 1, 1)
    assert resolve_ist_date("next Monday 10 am", mon) == date(2027, 1, 4)
    assert resolve_ist_date("next week Wednesday", mon) == date(2027, 1, 6)
    assert resolve_ist_date("aaj shaam 7 baje", mon) == date(2026, 12, 28)
    assert resolve_ist_date("kal subah 9 baje", mon) == date(2026, 12, 29)
    assert resolve_ist_date("परवा संध्याकाळी ६ वाजता", mon) == date(2026, 12, 30)
    assert resolve_ist_date("5 January 10 am", mon) == date(2027, 1, 5)


def test_future_weekday_never_past_rejected(monkeypatch, tmp_path):
    client, main_mod = make_client(monkeypatch, tmp_path)
    # Pin server clock to Monday 28 Dec 2026 14:00 IST
    fake_now = datetime(2026, 12, 28, 14, 0, 0, tzinfo=IST)
    monkeypatch.setattr(main_mod, "now_ist", lambda: fake_now)

    # Model mistakenly returns TODAY morning (09:00 = past) for a Thursday utterance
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
                                    "task": "Doctor appointment",
                                    "remind_at_iso": "2026-12-28T09:00:00+05:30",
                                    "message_text": None,
                                    "reply_text": "ठीक है, रिमाइंडर सेट कर दिया है।",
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
        json={"text": "Remind Mummy on Thursday at 9 am for doctor appointment", "language": "en-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["needs_clarification"] is False
    assert body["created"]["type"] == "reminder"
    assert body["remind_at_iso"].startswith("2026-12-31T09:00")
    # English input must get English confirmation (no hard-coded Hindi!)
    assert "Got it" in body["reply_text"] or "reminder" in body["reply_text"].lower()


def test_today_past_time_rejected_in_input_language(monkeypatch, tmp_path):
    client, main_mod = make_client(monkeypatch, tmp_path)
    fake_now = datetime(2026, 12, 28, 14, 0, 0, tzinfo=IST)
    monkeypatch.setattr(main_mod, "now_ist", lambda: fake_now)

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
                                    "task": "Walk",
                                    "remind_at_iso": "2026-12-28T08:00:00+05:30",
                                    "message_text": None,
                                    "reply_text": "Reminder set!",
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
        json={"text": "Remind Mummy today at 8 am for walk", "language": "en-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert body["needs_clarification"] is True
    assert "already passed" in body["reply_text"]


# ---------------------- Language, Truthfulness, Guards ----------------------


def test_reply_lang_resolution():
    assert resolve_reply_lang("Who should I call today?", "en-IN") == "en"
    assert resolve_reply_lang("आज कोणाला कॉल करायचा आहे?", "mr-IN") == "mr"
    assert resolve_reply_lang("Mummy ko kal call karna hai", "hi-IN") == "hi"
    assert resolve_reply_lang("उद्या सकाळी आठवण कर", "hi-IN") == "mr"


def test_negation_creates_nothing(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    assert is_negated("Don't remind me about medicine tomorrow")
    assert is_negated("कल दवाई मत याद दिलाना")
    assert is_negated("आठवण नको करू")

    resp = client.post(
        "/api/intent",
        json={"text": "Don't remind me to call Papa tomorrow", "language": "en-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert "didn't create" in body["reply_text"]
    assert client.get("/api/reminders").json() == []


def test_two_tasks_clarifies_and_creates_nothing(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    assert has_multiple_tasks("Remind me to take medicine at 9 am and call Papa at 6 pm")
    assert has_multiple_tasks("दवाई याद दिलाना और पापा को बोलो मैं कल आऊँगा")

    resp = client.post(
        "/api/intent",
        json={
            "text": "Remind me to take medicine at 9 am and call Papa at 6 pm",
            "language": "en-IN",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert body["needs_clarification"] is True
    assert "two tasks" in body["reply_text"].lower()
    assert client.get("/api/reminders").json() == []


def test_unknown_person_clarifies_listing_family(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    family = ["Mummy", "Papa", "Dadi", "Jivhesh"]
    assert detect_unknown_person("Tell Rajesh I will come tomorrow", family) == "Rajesh"
    assert detect_unknown_person("राजेश को बोलो मैं कल आऊँगा", family) == "राजेश"
    assert detect_unknown_person("Mummy ko bolo main aa raha hoon", family) is None

    resp = client.post(
        "/api/intent",
        json={"text": "Tell Rajesh I will come tomorrow", "language": "en-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert body["person_name"] is None
    assert body["needs_clarification"] is True
    assert "Rajesh" in body["reply_text"]
    assert "Mummy" in body["reply_text"]


def test_truthfulness_guard_blocks_fake_confirmation_when_created_is_null(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    assert looks_like_confirmation("ठीक है, रिमाइंडर सेट कर दिया है।")
    assert looks_like_confirmation("I've set the reminder for you.")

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
                                    "person_name": None,
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": None,
                                    "reply_text": "I've set the reminder for you!",
                                    "needs_clarification": True,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post("/api/intent", json={"text": "Maybe later", "language": "en-IN"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert body["needs_clarification"] is True
    assert not looks_like_confirmation(body["reply_text"])
    assert "clarify" in body["reply_text"].lower()


def test_translate_retries_formal_when_english_chunks_remain(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    modes = []

    async def fake_post(self, url, **kwargs):
        mode = kwargs["json"]["mode"]
        modes.append(mode)
        if mode == "modern-colloquial":
            return httpx.Response(
                200,
                json={"translated_text": "कृपया अपना reading glasses ले आना"},
            )
        return httpx.Response(
            200,
            json={"translated_text": "कृपया अपना पढ़ने का चश्मा ले आइए"},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/translate",
        json={
            "text": "Please bring your reading glasses",
            "source_language": "en-IN",
            "target_language": "hi-IN",
        },
    )
    assert resp.status_code == 200
    assert modes == ["modern-colloquial", "formal"]
    assert "चश्मा" in resp.json()["translated_text"]
    assert "reading glasses" not in resp.json()["translated_text"].lower()
