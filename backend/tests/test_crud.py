import importlib
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("SARVAM_MOCK", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    import app.config as config
    import app.main as main

    importlib.reload(config)
    importlib.reload(main)
    return TestClient(main.app)


def test_seed_family_created_once(client):
    resp = client.get("/api/family")
    assert resp.status_code == 200
    members = resp.json()
    assert [m["name"] for m in members] == ["Mummy", "Papa", "Dadi", "Jivhesh"]
    # Second call must not re-seed
    assert len(client.get("/api/family").json()) == 4
    mummy = members[0]
    last = datetime.fromisoformat(mummy["last_talked_at"])
    assert timedelta(days=2, hours=23) < datetime.now(timezone.utc) - last < timedelta(days=3, hours=1)


def test_family_add_talked_delete(client):
    created = client.post(
        "/api/family",
        json={"name": "Kaka", "relation": "Uncle", "language": "mr-IN"},
    )
    assert created.status_code == 201
    member = created.json()
    assert member["last_talked_at"] is None

    talked = client.patch(f"/api/family/{member['id']}/talked")
    assert talked.status_code == 200
    assert talked.json()["last_talked_at"] is not None

    deleted = client.delete(f"/api/family/{member['id']}")
    assert deleted.json() == {"deleted": True, "id": member["id"]}
    assert client.delete(f"/api/family/{member['id']}").status_code == 404
    assert client.patch("/api/family/9999/talked").json()["error"]["code"] == "person_not_found"


def test_family_validation(client):
    assert client.post("/api/family", json={"name": "", "relation": "Uncle"}).status_code == 422
    assert (
        client.post(
            "/api/family",
            json={"name": "Kaka", "relation": "Uncle", "language": "fr-FR"},
        ).status_code
        == 422
    )


def test_reminders_crud(client):
    mummy = client.get("/api/family").json()[0]
    due = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    created = client.post(
        "/api/reminders",
        json={"title": "दवाई याद दिलाना", "person_id": mummy["id"], "due_at": due},
    )
    assert created.status_code == 201
    reminder = created.json()
    assert reminder["done"] is False

    assert [r["id"] for r in client.get("/api/reminders").json()] == [reminder["id"]]

    patched = client.patch(f"/api/reminders/{reminder['id']}", json={"done": True})
    assert patched.json()["done"] is True

    assert client.delete(f"/api/reminders/{reminder['id']}").json()["deleted"] is True
    assert client.get("/api/reminders").json() == []
    assert client.patch("/api/reminders/9999", json={"done": True}).status_code == 404


def test_reminder_unknown_person_and_validation(client):
    due = datetime.now(timezone.utc).isoformat()
    resp = client.post(
        "/api/reminders", json={"title": "x", "person_id": 9999, "due_at": due}
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "person_not_found"
    assert client.post("/api/reminders", json={"title": "", "due_at": due}).status_code == 422
    assert client.post("/api/reminders", json={"title": "x"}).status_code == 422


def test_messages_crud_and_filter(client):
    members = client.get("/api/family").json()
    mummy, papa = members[0], members[1]
    first = client.post(
        "/api/messages",
        json={"person_id": mummy["id"], "body": "मैं रविवार को आऊँगा", "language": "hi-IN"},
    )
    assert first.status_code == 201
    assert first.json()["direction"] == "out"
    client.post(
        "/api/messages",
        json={"person_id": papa["id"], "body": "मी रविवारी येईन", "language": "mr-IN"},
    )

    assert len(client.get("/api/messages").json()) == 2
    filtered = client.get(f"/api/messages?person_id={mummy['id']}").json()
    assert len(filtered) == 1 and filtered[0]["body"] == "मैं रविवार को आऊँगा"

    msg_id = first.json()["id"]
    assert client.delete(f"/api/messages/{msg_id}").json()["deleted"] is True
    assert client.delete(f"/api/messages/{msg_id}").status_code == 404


def test_message_validation_and_cascade_on_member_delete(client):
    assert (
        client.post("/api/messages", json={"person_id": 9999, "body": "hi"}).status_code
        == 404
    )
    mummy = client.get("/api/family").json()[0]
    assert (
        client.post("/api/messages", json={"person_id": mummy["id"], "body": ""}).status_code
        == 422
    )
    client.post("/api/messages", json={"person_id": mummy["id"], "body": "नमस्ते"})
    due = datetime.now(timezone.utc).isoformat()
    client.post(
        "/api/reminders",
        json={"title": "दवाई", "person_id": mummy["id"], "due_at": due},
    )
    client.delete(f"/api/family/{mummy['id']}")
    # Messages cascade-delete; reminder survives with person cleared
    assert client.get("/api/messages").json() == []
    reminders = client.get("/api/reminders").json()
    assert len(reminders) == 1 and reminders[0]["person_id"] is None
