"""CRUD endpoints: family members, reminders, messages.

Voice intent (Sarvam 105B, Day 2) will call the same creation paths the
forms use today; Mayura translation (Day 3) will run inside message
creation before the row is stored.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from .db import Database, FamilyMember, Message, Reminder, utcnow

router = APIRouter(prefix="/api", tags=["parivaar"])


class ApiProblem(Exception):
    def __init__(self, code: str, message: str, status: int = 404):
        self.code = code
        self.message = message
        self.status = status


async def api_problem_handler(_: Request, exc: ApiProblem) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status,
        content={"error": {"code": exc.code, "message": exc.message}},
    )


def get_db(request: Request):
    database: Database = request.app.state.database
    session = database.session()
    try:
        yield session
    finally:
        session.close()


# ------------------------------- schemas -------------------------------

LanguageCode = Literal["hi-IN", "mr-IN", "en-IN"]


class FamilyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    relation: str = Field(min_length=1, max_length=40)
    language: LanguageCode = "hi-IN"


class FamilyPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    relation: str | None = Field(default=None, min_length=1, max_length=40)
    language: LanguageCode | None = None


class ReminderCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    person_id: int | None = None
    due_at: datetime


class ReminderPatch(BaseModel):
    done: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    person_id: int | None = None
    due_at: datetime | None = None


class MessageCreate(BaseModel):
    person_id: int
    body: str = Field(min_length=1, max_length=2000)
    language: LanguageCode = "hi-IN"
    direction: Literal["out", "in"] = "out"


# ----------------------------- serializers -----------------------------


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite drops tzinfo; stored values are UTC
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def member_out(m: FamilyMember) -> dict:
    return {
        "id": m.id,
        "name": m.name,
        "relation": m.relation,
        "language": m.language,
        "last_talked_at": _iso(m.last_talked_at),
        "created_at": _iso(m.created_at),
    }


def reminder_out(r: Reminder) -> dict:
    return {
        "id": r.id,
        "title": r.title,
        "person_id": r.person_id,
        "due_at": _iso(r.due_at),
        "done": r.done,
        "created_at": _iso(r.created_at),
    }


def message_out(m: Message) -> dict:
    return {
        "id": m.id,
        "person_id": m.person_id,
        "body": m.body,
        "language": m.language,
        "direction": m.direction,
        "translated_text": m.translated_text,
        "translated_from": m.translated_from,
        "created_at": _iso(m.created_at),
    }


def _get_member(session: Session, member_id: int) -> FamilyMember:
    member = session.get(FamilyMember, member_id)
    if member is None:
        raise ApiProblem("person_not_found", "Family member not found.")
    return member


# ------------------------------- family --------------------------------


@router.get("/family")
def list_family(session: Session = Depends(get_db)) -> list[dict]:
    members = session.query(FamilyMember).order_by(FamilyMember.id).all()
    return [member_out(m) for m in members]


@router.post("/family", status_code=201)
def create_family(payload: FamilyCreate, session: Session = Depends(get_db)) -> dict:
    clean_name = payload.name.strip()
    if not clean_name:
        raise ApiProblem("invalid_name", "Please enter a family member name.", status=400)
    existing = (
        session.query(FamilyMember)
        .filter(func.lower(FamilyMember.name) == clean_name.lower())
        .first()
    )
    if existing is not None:
        raise ApiProblem(
            "duplicate_family_member",
            f"{clean_name} is already in your family list.",
            status=409,
        )
    member = FamilyMember(
        name=clean_name,
        relation=payload.relation.strip(),
        language=payload.language,
    )
    session.add(member)
    session.commit()
    return member_out(member)


@router.patch("/family/{member_id}")
def patch_family(
    member_id: int, payload: FamilyPatch, session: Session = Depends(get_db)
) -> dict:
    member = _get_member(session, member_id)
    if payload.name is not None:
        clean_name = payload.name.strip()
        if not clean_name:
            raise ApiProblem("invalid_name", "Please enter a family member name.", status=400)
        dup = (
            session.query(FamilyMember)
            .filter(
                func.lower(FamilyMember.name) == clean_name.lower(),
                FamilyMember.id != member_id,
            )
            .first()
        )
        if dup is not None:
            raise ApiProblem(
                "duplicate_family_member",
                f"{clean_name} is already in your family list.",
                status=409,
            )
        member.name = clean_name
    if payload.relation is not None:
        member.relation = payload.relation.strip()
    if payload.language is not None:
        member.language = payload.language
    session.commit()
    return member_out(member)


@router.patch("/family/{member_id}/talked")
def mark_talked(member_id: int, session: Session = Depends(get_db)) -> dict:
    member = _get_member(session, member_id)
    member.last_talked_at = utcnow()
    session.commit()
    return member_out(member)


@router.delete("/family/{member_id}")
def delete_family(member_id: int, session: Session = Depends(get_db)) -> dict:
    member = _get_member(session, member_id)
    if member.name.strip().lower() == "jivhesh" or member.relation.strip().lower() in ("you", "self"):
        raise ApiProblem(
            "cannot_delete_self",
            "You cannot remove yourself from the family list.",
            status=400,
        )
    deleted_messages = (
        session.query(Message)
        .filter(Message.person_id == member_id)
        .delete(synchronize_session=False)
    )
    deleted_reminders = (
        session.query(Reminder)
        .filter(Reminder.person_id == member_id)
        .delete(synchronize_session=False)
    )
    session.delete(member)
    session.commit()
    return {
        "deleted": True,
        "id": member_id,
        "deleted_reminders": deleted_reminders,
        "deleted_messages": deleted_messages,
    }


# ------------------------------ reminders ------------------------------


@router.get("/reminders")
def list_reminders(session: Session = Depends(get_db)) -> list[dict]:
    rows = (
        session.query(Reminder)
        .order_by(Reminder.done, Reminder.due_at)
        .all()
    )
    return [reminder_out(r) for r in rows]


@router.post("/reminders", status_code=201)
def create_reminder(payload: ReminderCreate, session: Session = Depends(get_db)) -> dict:
    if payload.person_id is not None:
        _get_member(session, payload.person_id)
    due_at = payload.due_at
    if due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=timezone.utc)
    else:
        due_at = due_at.astimezone(timezone.utc)
    if due_at <= utcnow():
        raise ApiProblem(
            "reminder_past_time",
            "Please choose a future date and time for this reminder.",
            status=400,
        )
    reminder = Reminder(
        title=payload.title.strip(),
        person_id=payload.person_id,
        due_at=due_at,
    )
    session.add(reminder)
    session.commit()
    return reminder_out(reminder)


@router.patch("/reminders/{reminder_id}")
def patch_reminder(
    reminder_id: int, payload: ReminderPatch, session: Session = Depends(get_db)
) -> dict:
    reminder = session.get(Reminder, reminder_id)
    if reminder is None:
        raise ApiProblem("reminder_not_found", "Reminder not found.")
    fields = payload.model_fields_set
    if "done" in fields and payload.done is not None:
        reminder.done = payload.done
    if "title" in fields and payload.title is not None:
        clean_title = payload.title.strip()
        if not clean_title:
            raise ApiProblem("invalid_title", "Reminder title cannot be empty.", status=400)
        reminder.title = clean_title
    if "person_id" in fields:
        if payload.person_id is not None:
            _get_member(session, payload.person_id)
        reminder.person_id = payload.person_id
    if "due_at" in fields and payload.due_at is not None:
        new_due = payload.due_at
        if new_due.tzinfo is None:
            new_due = new_due.replace(tzinfo=timezone.utc)
        else:
            new_due = new_due.astimezone(timezone.utc)
        if new_due <= utcnow():
            raise ApiProblem(
                "reminder_past_time",
                "Please choose a future date and time for this reminder.",
                status=400,
            )
        reminder.due_at = new_due
    session.commit()
    return reminder_out(reminder)


@router.delete("/reminders/{reminder_id}")
def delete_reminder(reminder_id: int, session: Session = Depends(get_db)) -> dict:
    reminder = session.get(Reminder, reminder_id)
    if reminder is None:
        raise ApiProblem("reminder_not_found", "Reminder not found.")
    session.delete(reminder)
    session.commit()
    return {"deleted": True, "id": reminder_id}


# ------------------------------ messages -------------------------------


@router.get("/messages")
def list_messages(
    person_id: int | None = None, session: Session = Depends(get_db)
) -> list[dict]:
    valid_ids = session.query(FamilyMember.id)
    query = session.query(Message).filter(Message.person_id.in_(valid_ids))
    if person_id is not None:
        query = query.filter(Message.person_id == person_id)
    rows = query.order_by(Message.created_at, Message.id).all()
    return [message_out(m) for m in rows]


@router.post("/messages", status_code=201)
async def create_message(
    payload: MessageCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict:
    _get_member(session, payload.person_id)
    body = payload.body.strip()
    source_lang = payload.language
    translated_text: str | None = None
    translated_from: str | None = None

    # Auto-translate non-English messages to English via Mayura when available.
    # Never lose a family message if translation fails.
    sarvam = getattr(request.app.state, "sarvam_client", None)
    if sarvam is not None and source_lang in ("hi-IN", "mr-IN"):
        try:
            tr = await sarvam.translate(body, source_lang, "en-IN")
            translated_text = tr["translated_text"]
            translated_from = source_lang
        except Exception:
            translated_text = None
            translated_from = None

    message = Message(
        person_id=payload.person_id,
        body=body,
        language=source_lang,
        direction=payload.direction,
        translated_text=translated_text,
        translated_from=translated_from,
    )
    session.add(message)
    session.commit()
    return message_out(message)


@router.delete("/messages/{message_id}")
def delete_message(message_id: int, session: Session = Depends(get_db)) -> dict:
    message = session.get(Message, message_id)
    if message is None:
        raise ApiProblem("message_not_found", "Message not found.")
    session.delete(message)
    session.commit()
    return {"deleted": True, "id": message_id}
