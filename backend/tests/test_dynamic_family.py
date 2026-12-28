"""Regression tests for dynamic family hardening, seed non-resurrection, and alias collision."""

from datetime import datetime, timedelta, timezone
import importlib
import json

import httpx
from fastapi.testclient import TestClient

from app.db import Database, FamilyMember, Message, Reminder
from app.intent_guards import IST, detect_unknown_person, match_member_by_alias
from app.seed import reset_demo_database


def make_client(monkeypatch, tmp_path, *, seed_demo: bool = True, key: str = "test-key"):
    db_path = tmp_path / "dyn_family.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SARVAM_MOCK", "0")
    monkeypatch.setenv("SARVAM_API_KEY", key)
    monkeypatch.setenv("PARIVAAR_SEED_DEMO", "1" if seed_demo else "0")

    import app.config as config
    import app.main as main

    importlib.reload(config)
    importlib.reload(main)
    return TestClient(main.app), main, db_path


def _clear_non_self(client):
    for m in client.get("/api/family").json():
        if m["relation"] != "You":
            assert client.delete(f"/api/family/{m['id']}").status_code == 200


def test_only_self_family_honest_en_hi_mr_replies(monkeypatch, tmp_path):
    client, _, _ = make_client(monkeypatch, tmp_path, seed_demo=True)
    _clear_non_self(client)
    assert [m["name"] for m in client.get("/api/family").json()] == ["Jivhesh"]

    async def fake_post(self, url, **kwargs):
        user_msg = kwargs["json"]["messages"][1]["content"]
        if "call" in user_msg.lower() or "कॉल" in user_msg:
            intent, person, task, msg = "ask_last_called", None, None, None
        elif "message" in user_msg.lower() or "बोलो" in user_msg or "सांग" in user_msg:
            intent, person, task, msg = "send_message", "Mummy", None, "Hello"
        else:
            intent, person, task, msg = "create_reminder", "Mummy", "walk", None
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": intent,
                                    "person_name": person,
                                    "task": task,
                                    "remind_at_iso": "2027-01-05T09:00:00+05:30",
                                    "message_text": msg,
                                    "reply_text": "Placeholder",
                                    "needs_clarification": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # EN / HI / MR who-to-call, reminder, message
    for text, lang, expected in [
        ("Who should I call today?", "en-IN", "add a family member"),
        ("आज किसे कॉल करना है?", "hi-IN", "परिवार का कोई सदस्य नहीं"),
        ("आज कोणाला कॉल करायचा आहे?", "mr-IN", "अजून कुटुंबातील"),
        ("Remind Mummy tomorrow at 9 am", "en-IN", "add a family member"),
        ("मम्मी को कल सुबह 9 बजे दवाई याद दिलाना", "hi-IN", "परिवार का कोई सदस्य नहीं"),
        ("बाबांना सांग मी येईन", "mr-IN", "अजून कुटुंबातील"),
    ]:
        r = client.post("/api/intent", json={"text": text, "language": lang}).json()
        assert r["created"] is None, f"Unexpected create for {text}: {r}"
        assert r["person_name"] is None
        assert expected in r["reply_text"].lower() or expected in r["reply_text"], f"Bad reply for {text}: {r}"


def test_dynamic_new_members_phonetic_and_relation_matching(monkeypatch, tmp_path):
    client, main_mod, _ = make_client(monkeypatch, tmp_path, seed_demo=True)
    _clear_non_self(client)

    for name, rel, lang in [
        ("Sneha", "Sister", "hi-IN"),
        ("Kaka", "Uncle", "mr-IN"),
        ("Ajoba", "Grandfather", "mr-IN"),
        ("Priya", "Friend", "en-IN"),
    ]:
        assert client.post("/api/family", json={"name": name, "relation": rel, "language": lang}).status_code == 201

    with main_mod.app.state.database.session() as session:
        members = session.query(FamilyMember).all()

    assert match_member_by_alias(members, "sneha").name == "Sneha"
    assert match_member_by_alias(members, "स्नेहा").name == "Sneha"
    assert match_member_by_alias(members, "प्रिया").name == "Priya"
    assert match_member_by_alias(members, "काका").name == "Kaka"
    assert match_member_by_alias(members, "आजोबा").name == "Ajoba"
    assert match_member_by_alias(members, "आतोबा").name == "Ajoba"
    assert match_member_by_alias(members, "Uncle").name == "Kaka"
    # Relation NOT in DB (no Aunt!) must NOT match anyone
    assert match_member_by_alias(members, "मावशी") is None
    assert detect_unknown_person("मावशीला सांग मी येतो", members) == "मावशी"
    # Deleted seed member Mummy must now be unknown!
    assert match_member_by_alias(members, "Mummy") is None
    assert detect_unknown_person("मम्मी को बोलो नमस्ते", members) == "मम्मी"


def test_rename_member_old_name_clarifies_new_name_works(monkeypatch, tmp_path):
    client, main_mod, _ = make_client(monkeypatch, tmp_path, seed_demo=True)
    mummy = next(m for m in client.get("/api/family").json() if m["name"] == "Mummy")
    assert client.patch(f"/api/family/{mummy['id']}", json={"name": "Amma"}).status_code == 200

    with main_mod.app.state.database.session() as session:
        members = session.query(FamilyMember).all()

    assert match_member_by_alias(members, "Amma").name == "Amma"
    assert match_member_by_alias(members, "Mummy") is None
    assert detect_unknown_person("Tell Mummy I am coming", members) == "Mummy"


def test_delete_member_with_items_preserves_reminders_safely(monkeypatch, tmp_path):
    client, _, _ = make_client(monkeypatch, tmp_path, seed_demo=True)
    mummy = next(m for m in client.get("/api/family").json() if m["name"] == "Mummy")
    assert len([r for r in client.get("/api/reminders").json() if r["person_id"] == mummy["id"]]) >= 1
    assert len([m for m in client.get("/api/messages").json() if m["person_id"] == mummy["id"]]) >= 1

    assert client.delete(f"/api/family/{mummy['id']}").status_code == 200
    rems = client.get("/api/reminders").json()
    # Reminder survives with person_id=None (shown as Everyone), no crash!
    assert len(rems) == 3
    assert any(r["person_id"] is None for r in rems)
    # Messages for deleted member cascade cleanly
    assert not any(m["person_id"] == mummy["id"] for m in client.get("/api/messages").json())


def test_seed_does_not_resurrect_after_delete_and_restart(monkeypatch, tmp_path):
    client, _, db_path = make_client(monkeypatch, tmp_path, seed_demo=True)
    assert len(client.get("/api/family").json()) == 4
    # Delete ALL non-self members and ALL reminders
    _clear_non_self(client)
    for r in client.get("/api/reminders").json():
        assert client.delete(f"/api/reminders/{r['id']}").status_code == 200
    assert len(client.get("/api/family").json()) == 1
    assert len(client.get("/api/reminders").json()) == 0
    assert len(client.get("/api/messages").json()) == 0

    # Simulate backend restart against the SAME DB with seed_demo=True
    restarted = Database(f"sqlite:///{db_path}", seed_demo=True)
    with restarted.session() as session:
        assert session.query(FamilyMember).count() == 1
        assert session.query(Reminder).count() == 0
        assert session.query(Message).count() == 0

    # Only explicit reset CLI restores the clean 4/3/3 seed!
    inserted = reset_demo_database(restarted, confirm=True)
    assert inserted == {"family_members": 4, "reminders": 3, "messages": 3}


def test_baba_not_hijacked_by_papa_alias(monkeypatch, tmp_path):
    client, main_mod, _ = make_client(monkeypatch, tmp_path, seed_demo=True)
    # Duplicate Papa blocked with 409
    assert client.post("/api/family", json={"name": "Papa", "relation": "Dad", "language": "hi-IN"}).status_code == 409
    # Real person literally named "Baba" is ALLOWED and MUST match Baba, NOT Papa!
    res = client.post("/api/family", json={"name": "Baba", "relation": "Grandfather", "language": "mr-IN"})
    assert res.status_code == 201

    with main_mod.app.state.database.session() as session:
        members = session.query(FamilyMember).all()
    assert match_member_by_alias(members, "Baba").name == "Baba"
    assert match_member_by_alias(members, "baba").name == "Baba"
    assert match_member_by_alias(members, "Papa").name == "Papa"
