from datetime import datetime, timedelta, timezone
import re

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import get_settings
from .crud import ApiProblem, api_problem_handler, router as crud_router
from .db import Database, FamilyMember, Message, Reminder
from .sarvam_client import IST, SarvamClient, SarvamError, now_ist

settings = get_settings()
client = SarvamClient(settings)

app = FastAPI(title="Parivaar — Family Voice Assistant", version="0.2.0")
app.state.database = Database(settings.database_url)
app.include_router(crud_router)
app.add_exception_handler(ApiProblem, api_problem_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(SarvamError)
async def sarvam_error_handler(_: Request, exc: SarvamError) -> JSONResponse:
    error: dict[str, str] = {"code": exc.code, "message": exc.message}
    if exc.detail:
        error["detail"] = exc.detail
    return JSONResponse(status_code=exc.status, content={"error": error})


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2500)
    language_code: str = "hi-IN"


class IntentRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    language: str = "hi-IN"


_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "mummy": ("mummy", "mom", "माँ", "मम्मी", "आई"),
    "papa": ("papa", "dad", "पिता", "पापा", "बाबा"),
    "dadi": ("dadi", "grandmother", "grandma", "दादी", "आजी"),
}


def _match_member(
    members: list[FamilyMember], person_name: str | None
) -> FamilyMember | None:
    if not person_name:
        return None
    needle = person_name.strip().lower()
    if not needle:
        return None
    for m in members:
        if m.name.lower() == needle:
            return m
    for m in members:
        aliases = _NAME_ALIASES.get(m.name.lower(), ())
        if needle in aliases:
            return m
    return None


def _last_called_reply(member: FamilyMember, language: str, now_utc: datetime) -> str:
    lang = "mr" if language.startswith("mr") else ("en" if language.startswith("en") else "hi")
    if member.last_talked_at is None:
        return {
            "hi": f"{member.name} से अभी तक बात नहीं हुई है। आज कॉल कर लीजिए!",
            "mr": f"{member.name} यांच्याशी अद्याप बोलणं झालं नाही. आज कॉल करा!",
            "en": f"You haven't spoken to {member.name} yet. Give them a call today!",
        }[lang]
    then = member.last_talked_at
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    now_local = now_utc.astimezone(IST).date()
    then_local = then.astimezone(IST).date()
    days = (now_local - then_local).days
    if days <= 0:
        return {
            "hi": f"{member.name} से आज ही बात हुई है।",
            "mr": f"{member.name} यांच्याशी आजच बोलणं झालं आहे.",
            "en": f"You already spoke to {member.name} today.",
        }[lang]
    if days == 1:
        return {
            "hi": f"{member.name} से आखिरी बार कल बात हुई थी।",
            "mr": f"{member.name} यांच्याशी शेवटचं बोलणं काल झालं होतं.",
            "en": f"You last spoke to {member.name} yesterday.",
        }[lang]
    return {
        "hi": f"{member.name} से आखिरी बार {days} दिन पहले बात हुई थी। आज कॉल कर लीजिए?",
        "mr": f"{member.name} यांच्याशी शेवटचं बोलणं {days} दिवसांपूर्वी झालं होतं. आज कॉल करायचा का?",
        "en": f"You last spoke to {member.name} {days} days ago. Call today?",
    }[lang]


def _has_tomorrow_word(text: str) -> bool:
    lower = text.lower()
    if any(w in text for w in ("कल", "उद्या")):
        return True
    return bool(re.search(r"\b(kal|tomorrow|udya)\b", lower))


def _normalize_lang(language: str) -> str:
    if language in ("hi-IN", "mr-IN", "en-IN"):
        return language
    if language.startswith("mr"):
        return "mr-IN"
    if language.startswith("en"):
        return "en-IN"
    return "hi-IN"


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "mock_mode": settings.sarvam_mock,
        "api_key_configured": bool(settings.sarvam_api_key),
    }


@app.post("/api/transcribe")
async def transcribe(file: UploadFile = File(...)) -> dict:
    audio = await file.read()
    if not audio:
        raise SarvamError(
            code="empty_audio",
            message="The uploaded audio was empty. Please record again.",
            status=400,
        )
    return await client.transcribe(
        audio,
        filename=file.filename or "recording.webm",
        content_type=file.content_type or "audio/webm",
    )


@app.post("/api/speak")
async def speak(payload: SpeakRequest) -> dict:
    return await client.speak(payload.text, payload.language_code)


@app.post("/api/intent")
async def intent_action(payload: IntentRequest, request: Request) -> dict:
    database: Database = request.app.state.database
    current_ist = now_ist()
    current_utc = current_ist.astimezone(timezone.utc)

    with database.session() as session:
        members = session.query(FamilyMember).order_by(FamilyMember.id).all()
        family_names = [m.name for m in members]

        result, is_mock = await client.parse_intent(
            payload.text, payload.language, family_names, now=current_ist
        )

        # Never invent a family member; only keep a matched DB member name.
        matched = _match_member(members, result.person_name)
        safe_person_name = matched.name if matched else None
        reply_text = result.reply_text
        needs_clarification = result.needs_clarification
        remind_at_iso = result.remind_at_iso
        created: dict | None = None

        if result.intent == "ask_last_called":
            if matched is not None:
                reply_text = _last_called_reply(matched, payload.language, current_utc)
                needs_clarification = False
            else:
                needs_clarification = True
                if not reply_text.strip():
                    reply_text = (
                        "कोणाबद्दल विचारायचं आहे?"
                        if payload.language.startswith("mr")
                        else "आप किसके बारे में पूछ रहे हैं?"
                    )

        elif result.intent == "create_reminder":
            if not needs_clarification and remind_at_iso and (result.task or "").strip():
                try:
                    due_dt = datetime.fromisoformat(remind_at_iso)
                    if due_dt.tzinfo is None:
                        due_dt = due_dt.replace(tzinfo=IST)
                except ValueError:
                    due_dt = None

                if due_dt is None:
                    needs_clarification = True
                    remind_at_iso = None
                    reply_text = (
                        "कृपया वेळ पुन्हा सांगा."
                        if payload.language.startswith("mr")
                        else "कृपया समय दोबारा बताइए।"
                    )
                else:
                    # Deterministic guard: if utterance explicitly says tomorrow but model
                    # picked today's date in IST, advance by +1 day before past-time check.
                    due_ist = due_dt.astimezone(IST)
                    if (
                        _has_tomorrow_word(payload.text)
                        and due_ist.date() == current_ist.date()
                    ):
                        due_ist = due_ist + timedelta(days=1)
                        remind_at_iso = due_ist.isoformat()

                    if due_ist.astimezone(timezone.utc) <= current_utc:
                        needs_clarification = True
                        remind_at_iso = None
                        reply_text = (
                            "ही वेळ निघून गेली आहे. पुढची कोणती वेळ लावायची?"
                            if payload.language.startswith("mr")
                            else "यह समय बीत चुका है। आगे का कौन सा समय लगाऊँ?"
                        )
                    else:
                        reminder = Reminder(
                            title=result.task.strip(),
                            person_id=matched.id if matched else None,
                            due_at=due_ist.astimezone(timezone.utc),
                        )
                        session.add(reminder)
                        session.commit()
                        created = {"type": "reminder", "id": reminder.id}
            else:
                needs_clarification = True

        elif result.intent == "send_message":
            if matched is None:
                needs_clarification = True
                names = ", ".join(family_names) if family_names else ""
                if payload.language.startswith("mr"):
                    reply_text = (
                        f"हा संदेश कोणाला पाठवायचा आहे? कुटुंबात: {names}."
                        if names
                        else "हा संदेश कोणाला पाठवायचा आहे?"
                    )
                elif payload.language.startswith("en"):
                    reply_text = (
                        f"Who should I send this message to? Your family members are: {names}."
                        if names
                        else "Who should I send this message to?"
                    )
                else:
                    reply_text = (
                        f"यह संदेश किसे भेजना है? परिवार में: {names}।"
                        if names
                        else "यह संदेश किसे भेजना है?"
                    )
            elif not needs_clarification and (result.message_text or "").strip():
                message = Message(
                    person_id=matched.id,
                    body=result.message_text.strip(),
                    language=_normalize_lang(payload.language),
                    direction="out",
                )
                session.add(message)
                session.commit()
                created = {"type": "message", "id": message.id}
            else:
                needs_clarification = True

        return {
            "intent": result.intent,
            "person_name": safe_person_name,
            "task": result.task,
            "remind_at_iso": remind_at_iso,
            "message_text": result.message_text,
            "reply_text": reply_text,
            "needs_clarification": needs_clarification,
            "created": created,
            "mock": is_mock,
        }
