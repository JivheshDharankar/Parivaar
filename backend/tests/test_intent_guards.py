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
    is_vague_request,
    looks_like_confirmation,
    match_member_by_alias,
    resolve_ist_date,
    resolve_reply_lang,
    strip_echo_prefix,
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


def test_reply_lang_overrides_mismatched_ui_language():
    assert resolve_reply_lang("Who should I call today?", "hi-IN") == "en"
    assert resolve_reply_lang("Who should I call today?", "mr-IN") == "en"
    assert resolve_reply_lang("आज कोणाला कॉल करायचा आहे?", "en-IN") == "mr"
    assert resolve_reply_lang("बाबांना उद्या सकाळी आठवण कर", "en-IN") == "mr"
    assert resolve_reply_lang("पापा को कल सुबह दवा याद दिलाना", "en-IN") == "hi"
    assert resolve_reply_lang("Mummy ko bolo main kal aa raha hoon", "en-IN") == "hi"


def test_marathi_negation_exact_sentence_creates_nothing(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    assert is_negated("बाबांना औषधाची आठवण करू नको")
    assert is_negated("मला आठवण नको")
    assert is_negated("नाही आठवण लावायची")
    assert is_negated("उद्या पापांना सांगू नका")
    assert not is_negated("बाहेर पाऊस पडतोय का? नाही, थंड हवा आहे.")

    resp = client.post(
        "/api/intent",
        json={"text": "बाबांना औषधाची आठवण करू नको", "language": "en-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert "नाही" in body["reply_text"]  # Marathi reply even with mismatched en-IN!
    assert client.get("/api/reminders").json() == []


def test_vague_hi_mr_en_requests_clarify_in_same_language(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    for text, expected_sub in [
        ("वो काम बाद में याद दिलाना", "स्पष्ट"),
        ("ते काम नंतर सांग", "स्पष्ट"),
        ("that thing later", "clarify"),
    ]:
        assert is_vague_request(text), f"Expected vague: {text}"
        resp = client.post("/api/intent", json={"text": text, "language": "en-IN"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["created"] is None
        assert body["needs_clarification"] is True
        assert expected_sub in body["reply_text"].lower() or expected_sub in body["reply_text"]


def test_person_aliases_and_confirmation_repeat_details(monkeypatch, tmp_path):
    client, main_mod = make_client(monkeypatch, tmp_path)
    fake_now = datetime(2026, 12, 28, 14, 0, 0, tzinfo=IST)
    monkeypatch.setattr(main_mod, "now_ist", lambda: fake_now)

    # Model returns person_name=None even though user explicitly wrote "बाबांना"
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
                                    "task": "फिरायला जाणे",
                                    "remind_at_iso": "2026-12-29T07:00:00+05:30",
                                    "message_text": None,
                                    "reply_text": "ठीक है, सेट कर दिया।",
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
        json={"text": "उद्या सकाळी ७ वाजता बाबांना फिरायला जायची आठवण कर", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["person_name"] == "Papa"
    assert body["created"]["type"] == "reminder"
    # Confirmation MUST be in Marathi and repeat person + task + date/time!
    assert "Papa" in body["reply_text"]
    assert "फिरायला जाणे" in body["reply_text"]
    assert "29" in body["reply_text"]
    assert "आठवण" in body["reply_text"]


def test_general_reply_strips_echo_prefix(monkeypatch, tmp_path):
    assert strip_echo_prefix("आज खूप ऊन आहे. पाणी प्या आणि काळजी घ्या.", "आज खूप ऊन आहे") == "पाणी प्या आणि काळजी घ्या."
    client, _ = make_client(monkeypatch, tmp_path)

    async def fake_post(self, url, **kwargs):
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
                                    "reply_text": "आज खूप ऊन आहे. काळजी घ्या आणि पाणी प्या.",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post("/api/intent", json={"text": "आज खूप ऊन आहे", "language": "en-IN"})
    assert resp.status_code == 200
    reply = resp.json()["reply_text"]
    assert not reply.startswith("आज खूप ऊन आहे")
    assert "काळजी घ्या" in reply


def test_translate_rejects_hallucinated_weekday_time_after_formal_retry(monkeypatch, tmp_path):
    client, _ = make_client(monkeypatch, tmp_path)
    modes = []

    async def fake_post(self, url, **kwargs):
        modes.append(kwargs["json"]["mode"])
        return httpx.Response(
            200,
            json={"translated_text": "सोमवारी सकाळी 9:00 AM ला भेटा"},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    resp = client.post(
        "/api/translate",
        json={
            "text": "Take care of yourself",
            "source_language": "en-IN",
            "target_language": "mr-IN",
        },
    )
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "translate_bad_output"
    assert modes == ["modern-colloquial", "formal"]


def test_alias_helper_maps_hindi_and_marathi_forms():
    from types import SimpleNamespace

    members = [
        SimpleNamespace(name="Mummy"),
        SimpleNamespace(name="Papa"),
        SimpleNamespace(name="Dadi"),
    ]
    assert match_member_by_alias(members, "बाबांना").name == "Papa"
    assert match_member_by_alias(members, "बाबा").name == "Papa"
    assert match_member_by_alias(members, "आईला").name == "Mummy"
    assert match_member_by_alias(members, "मम्मी").name == "Mummy"
    assert match_member_by_alias(members, "आजीला").name == "Dadi"
    assert match_member_by_alias(members, "दादी").name == "Dadi"
    assert match_member_by_alias(members, "राजेश") is None
    assert detect_unknown_person("बाबांना सांग मी संध्याकाळी उशिरा येईन", ["Mummy", "Papa", "Dadi", "Jivhesh"]) is None
    assert detect_unknown_person("स्नेहाला सांग मी येत आहे", ["Mummy", "Papa", "Dadi", "Jivhesh"]) == "स्नेहा"


def test_unknown_recipient_guard_all_languages_and_no_false_positives(monkeypatch, tmp_path):
    family = ["Mummy", "Papa", "Dadi", "Jivhesh"]
    # Exact previously-failing Marathi forms + Hindi/English unknown forms
    assert detect_unknown_person("अज्ञातझक्स व्यक्तीला उद्या सकाळी ८ वाजता आठवण कर", family) == "अज्ञातझक्स व्यक्ती"
    assert detect_unknown_person("रोहनझक्स यांना उद्या कॉल करायची आठवण कर", family) == "रोहनझक्स"
    assert detect_unknown_person("रोहनझक्स को कल सुबह 9 बजे दवाई याद दिलाना", family) == "रोहनझक्स"
    assert detect_unknown_person("Remind Zorkman tomorrow at 9 am", family) == "Zorkman"
    assert detect_unknown_person("Remind me to call Zorvax tomorrow at 7 pm", family) == "Zorvax"
    assert detect_unknown_person("Tell Blorpx I will reach late", family) == "Blorpx"
    assert detect_unknown_person("Kiranx ko kal subah yaad dilana", family) == "Kiranx"

    # Non-person stopwords and Marathi honorific/infinitive forms must NOT trigger
    assert detect_unknown_person("मम्मी यांना उद्या सकाळी ८ वाजता आठवण कर", family) is None
    assert detect_unknown_person("रविवार को सुबह 9 बजे दवा लेना", family) is None
    assert detect_unknown_person("सुबह को फिरायला जायचे आहे", family) is None
    assert detect_unknown_person("उद्या सकाळी ७ वाजता बाबांना फिरायला जायची आठवण कर", family) is None
    assert detect_unknown_person("Remind me to call back tomorrow at 7 pm", family) is None
    assert detect_unknown_person("Call the doctor tomorrow at 10 am", family) is None
    assert detect_unknown_person("Remind me to call home tonight", family) is None

    # End-to-end API checks: never create reminder under Everyone for unknown recipients
    client, _ = make_client(monkeypatch, tmp_path)
    cases = [
        ("अज्ञातझक्स व्यक्तीला उद्या सकाळी 8 वाजता आठवण कर", "mr-IN", "अज्ञातझक्स व्यक्ती"),
        ("रोहनझक्स यांना उद्या कॉल करायची आठवण कर", "mr-IN", "रोहनझक्स"),
        ("रोहनझक्स को कल सुबह 9 बजे दवाई याद दिलाना", "hi-IN", "रोहनझक्स"),
        ("Remind Zorkman tomorrow at 9 am", "en-IN", "Zorkman"),
    ]
    for text, lang, expected_name in cases:
        resp = client.post("/api/intent", json={"text": text, "language": lang})
        assert resp.status_code == 200
        body = resp.json()
        assert body["created"] is None, f"Unexpectedly created for {text}: {body}"
        assert body["person_name"] is None
        assert body["needs_clarification"] is True
        assert expected_name in body["reply_text"], f"Missing {expected_name} in {body['reply_text']}"
    assert client.get("/api/reminders").json() == []
    assert client.get("/api/messages").json() == []


def test_post_model_unknown_person_never_saves_everyone_or_generic_message(monkeypatch, tmp_path):
    client, main_mod = make_client(monkeypatch, tmp_path)
    fake_now = datetime(2026, 12, 28, 14, 0, 0, tzinfo=IST)
    monkeypatch.setattr(main_mod, "now_ist", lambda: fake_now)

    # Case 1: Model returns create_reminder with unknown person_name="Zorkman"
    async def fake_reminder(self, url, **kwargs):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "create_reminder",
                                    "person_name": "Zorkman",
                                    "task": "Call Zorkman",
                                    "remind_at_iso": "2026-12-29T09:00:00+05:30",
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

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_reminder)
    resp = client.post(
        "/api/intent",
        json={"text": "Schedule a meeting tomorrow at 9 am", "language": "en-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert body["needs_clarification"] is True
    assert body["person_name"] is None
    assert "Zorkman" in body["reply_text"]
    assert "Mummy" in body["reply_text"]
    assert client.get("/api/reminders").json() == []

    # Case 2: Model returns send_message with unknown Hindi person_name="बबलूझक्स"
    async def fake_msg(self, url, **kwargs):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "send_message",
                                    "person_name": "बबलूझक्स",
                                    "task": None,
                                    "remind_at_iso": None,
                                    "message_text": "कल मिलूंगा",
                                    "reply_text": "संदेश सेव कर दिया",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_msg)
    resp = client.post(
        "/api/intent",
        json={"text": "कल मिलूंगा", "language": "hi-IN"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] is None
    assert body["needs_clarification"] is True
    assert "बबलूझक्स" in body["reply_text"]
    assert client.get("/api/messages").json() == []


def test_punctuation_only_input_replies_in_ui_language(monkeypatch, tmp_path):
    assert resolve_reply_lang("...", "en-IN") == "en"
    assert resolve_reply_lang("...", "mr-IN") == "mr"
    assert resolve_reply_lang("...", "hi-IN") == "hi"
    assert resolve_reply_lang("???", "en-IN") == "en"
    assert resolve_reply_lang("12345", "mr-IN") == "mr"
    assert is_vague_request("...")
    assert is_vague_request("???")

    client, _ = make_client(monkeypatch, tmp_path)
    en_resp = client.post("/api/intent", json={"text": "...", "language": "en-IN"}).json()
    assert en_resp["created"] is None
    assert en_resp["needs_clarification"] is True
    assert "clarify" in en_resp["reply_text"].lower()

    mr_resp = client.post("/api/intent", json={"text": "...", "language": "mr-IN"}).json()
    assert mr_resp["created"] is None
    assert mr_resp["needs_clarification"] is True
    assert "स्पष्ट" in mr_resp["reply_text"]

    hi_resp = client.post("/api/intent", json={"text": "...", "language": "hi-IN"}).json()
    assert hi_resp["created"] is None
    assert hi_resp["needs_clarification"] is True
    assert "स्पष्ट" in hi_resp["reply_text"] and "बताइए" in hi_resp["reply_text"]
