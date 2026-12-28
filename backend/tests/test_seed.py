"""Tests for idempotent relative-time IST demo seeding and safe reset."""

from datetime import datetime, timedelta, timezone
import importlib

import pytest
from fastapi.testclient import TestClient

from app.db import Database, FamilyMember, Message, Reminder
from app.seed import IST, reset_demo_database, seed_demo_data


def test_seed_demo_is_idempotent_and_future_ist(tmp_path):
    db = Database(f"sqlite:///{tmp_path}/seed_test.db", seed_demo=False)
    db._ensure_initialized()

    # Fixed reference: 28 Dec 2026, 20:30 IST (after today's 19:30 slot -> rolls to tomorrow)
    fixed_now = datetime(2026, 12, 28, 20, 30, 0, tzinfo=IST).astimezone(timezone.utc)

    with db.session_factory() as session:
        # Clear family seeded by _ensure_initialized(include_demo_items=False)
        session.query(FamilyMember).delete()
        session.commit()

        first = seed_demo_data(session, now=fixed_now, include_demo_items=True)
        assert first == {"family_members": 4, "reminders": 3, "messages": 3}

        # Every seeded reminder MUST be strictly in the future relative to seed time
        reminders = session.query(Reminder).all()
        assert len(reminders) == 3
        for r in reminders:
            due = r.due_at if r.due_at.tzinfo else r.due_at.replace(tzinfo=timezone.utc)
            assert due > fixed_now

        # Running seed a second time inserts nothing (idempotent)
        second = seed_demo_data(session, now=fixed_now, include_demo_items=True)
        assert second == {"family_members": 0, "reminders": 0, "messages": 0}
        assert session.query(FamilyMember).count() == 4
        assert session.query(Reminder).count() == 3
        assert session.query(Message).count() == 3

        # Seeded messages include English translations
        for m in session.query(Message).all():
            assert m.translated_text
            assert m.translated_from in ("hi-IN", "mr-IN")


def test_seed_never_overwrites_existing_user_rows(tmp_path):
    db = Database(f"sqlite:///{tmp_path}/prod_safe.db", seed_demo=False)
    db._ensure_initialized()

    with db.session_factory() as session:
        mummy = session.query(FamilyMember).filter_by(name="Mummy").first()
        user_reminder = Reminder(
            title="Real user reminder",
            person_id=mummy.id,
            due_at=datetime.now(timezone.utc) + timedelta(days=3),
            done=False,
        )
        user_message = Message(
            person_id=mummy.id,
            body="Real user message",
            language="hi-IN",
            direction="out",
        )
        session.add_all([user_reminder, user_message])
        session.commit()

        # Re-running with include_demo_items=True must NOT wipe or inject demo rows
        res = seed_demo_data(session, include_demo_items=True)
        assert res == {"family_members": 0, "reminders": 0, "messages": 0}
        assert [r.title for r in session.query(Reminder).all()] == ["Real user reminder"]
        assert [m.body for m in session.query(Message).all()] == ["Real user message"]


def test_reset_demo_requires_explicit_confirmation(tmp_path):
    db = Database(f"sqlite:///{tmp_path}/reset_test.db", seed_demo=False)
    with pytest.raises(ValueError, match="confirm=True"):
        reset_demo_database(db, confirm=False)

    res = reset_demo_database(db, confirm=True)
    assert res == {"family_members": 4, "reminders": 3, "messages": 3}


def test_startup_seeds_clean_demo_when_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/auto_seed.db")
    monkeypatch.setenv("SARVAM_MOCK", "1")
    monkeypatch.setenv("PARIVAAR_SEED_DEMO", "1")

    import app.config as config
    import app.main as main

    importlib.reload(config)
    importlib.reload(main)
    client = TestClient(main.app)

    assert len(client.get("/api/family").json()) == 4
    reminders = client.get("/api/reminders").json()
    messages = client.get("/api/messages").json()
    assert len(reminders) == 3
    assert len(messages) == 3
    now_utc = datetime.now(timezone.utc)
    for r in reminders:
        assert datetime.fromisoformat(r["due_at"]) > now_utc
    for m in messages:
        assert m["translated_text"]


def test_empty_database_url_falls_back_to_sqlite(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "   ")
    import app.config as config

    importlib.reload(config)
    assert config.get_settings().database_url == "sqlite:///./parivaar.db"
