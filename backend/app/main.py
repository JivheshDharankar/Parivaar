from datetime import datetime, timedelta, timezone
import re
import time

from fastapi import BackgroundTasks, FastAPI, File, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import get_settings
from .crud import ApiProblem, api_problem_handler, message_out, router as crud_router
from .db import Database, FamilyMember, Message, Reminder
from .intent_guards import (
    detect_unknown_person,
    get_clarify_reply,
    get_confirm_message_saved_reply,
    get_confirm_reminder_reply,
    get_echo_fallback,
    get_invalid_time_reply,
    get_negation_reply,
    get_no_family_reply,
    get_past_time_reply,
    get_two_task_reply,
    get_unknown_person_reply,
    has_multiple_tasks,
    is_negated,
    is_vague_request,
    looks_like_confirmation,
    match_member_by_alias,
    match_member_in_text,
    needs_language_fix,
    resolve_ist_date,
    resolve_reply_lang,
    strip_echo_prefix,
)
from .sarvam_client import IST, SarvamClient, SarvamError, now_ist

settings = get_settings()
client = SarvamClient(settings)

app = FastAPI(title="Parivaar — Family Voice Assistant", version="0.2.0")
app.state.database = Database(settings.database_url, seed_demo=settings.seed_demo)
app.state.sarvam_client = client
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


class TranslateRequest(BaseModel):
    text: str = ""
    source_language: str
    target_language: str


def _match_member(
    members: list[FamilyMember], person_name: str | None
) -> FamilyMember | None:
    return match_member_by_alias(members, person_name)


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


def _is_self_member(member: FamilyMember) -> bool:
    name = (member.name or "").strip().lower()
    relation = (member.relation or "").strip().lower()
    return name == "jivhesh" or relation in ("you", "self", "मी", "मैं", "आप")


def _oldest_family_member(members: list[FamilyMember]) -> FamilyMember | None:
    candidates = [m for m in members if not _is_self_member(m)]
    if not candidates:
        return None

    def sort_key(m: FamilyMember):
        if m.last_talked_at is None:
            return (0, datetime.min.replace(tzinfo=timezone.utc))
        ts = m.last_talked_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (1, ts.astimezone(timezone.utc))

    return min(candidates, key=sort_key)


def _recommend_call_reply(member: FamilyMember, language: str, now_utc: datetime) -> str:
    lang = "mr" if language.startswith("mr") else ("en" if language.startswith("en") else "hi")
    if member.last_talked_at is None:
        return {
            "hi": f"आज {member.name} को कॉल कीजिए, उनसे अभी तक बात नहीं हुई है।",
            "mr": f"आज {member.name} यांना कॉल करा, त्यांच्याशी अजून बोलणं झालं नाही.",
            "en": f"Call {member.name} today — you haven't spoken to them yet.",
        }[lang]
    then = member.last_talked_at
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    days = (now_utc.astimezone(IST).date() - then.astimezone(IST).date()).days
    if days <= 0:
        return {
            "hi": f"आज सबसे बात हो चुकी है! फिर भी {member.name} को एक बार हैलो कह दीजिए?",
            "mr": f"आज सगळ्यांशी बोलणं झालं आहे! तरीही {member.name} यांना एकदा हॅलो म्हणायचं का?",
            "en": f"You've already spoken to everyone today! Maybe check in on {member.name} again?",
        }[lang]
    if days == 1:
        return {
            "hi": f"आज {member.name} को कॉल कीजिए, उनसे कल बात हुई थी।",
            "mr": f"आज {member.name} यांना कॉल करा, त्यांच्याशी काल बोलणं झालं होतं.",
            "en": f"Call {member.name} today — you last spoke yesterday.",
        }[lang]
    return {
        "hi": f"आज {member.name} को कॉल कीजिए, उनसे {days} दिन पहले बात हुई थी।",
        "mr": f"आज {member.name} यांना कॉल करा, त्यांच्याशी {days} दिवसांपूर्वी बोलणं झालं होतं.",
        "en": f"Call {member.name} today — you last spoke {days} days ago.",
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


_ECHO_FALLBACKS = {
    "mr": "अरेरे, समजलं मला. काळजी करू नका, सगळं ठीक होईल. घरी कोणाशी तरी बोलून पाहिलंत का?",
    "hi": "अरे, समझ गया। चिंता मत कीजिए, सब ठीक हो जाएगा। घर पर किसी से बात करके देखिए।",
    "en": "I hear you. Don't worry, everything will be alright. Have you talked to someone at home today?",
}

_CLARIFY_FALLBACKS = {
    "mr": "थोडं स्पष्ट सांगाल का? काय आणि कधी आठवण करायची आहे?",
    "hi": "थोड़ा स्पष्ट बताइए, क्या और कब याद दिलाना है?",
    "en": "Could you clarify what and when?",
}


def _lang_key(language: str) -> str:
    if language.startswith("mr"):
        return "mr"
    if language.startswith("en"):
        return "en"
    return "hi"


def _echo_fallback(language: str) -> str:
    return _ECHO_FALLBACKS[_lang_key(language)]


def _clarify_fallback(language: str) -> str:
    return _CLARIFY_FALLBACKS[_lang_key(language)]


def _reply_fallback(language: str, intent: str, needs_clarification: bool) -> str:
    if needs_clarification or intent in ("create_reminder", "send_message", "unclear"):
        return _clarify_fallback(language)
    return _echo_fallback(language)


async def _translate_message_in_background(
    database: Database,
    sarvam_client,
    message_id: int,
    msg_body: str,
    msg_lang: str,
) -> None:
    """Translate a saved message to English after /api/intent has already replied.

    Keeps intent + confirmation TTS latency low; never loses a family message on outage.
    """
    try:
        tr = await sarvam_client.translate(msg_body, msg_lang, "en-IN")
        translated_text = tr["translated_text"]
    except Exception:
        return
    with database.session() as session:
        row = session.get(Message, message_id)
        if row is not None and row.translated_text is None:
            row.translated_text = translated_text
            row.translated_from = msg_lang
            session.commit()


@app.post("/api/intent")
async def intent_action(
    payload: IntentRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict:
    database: Database = request.app.state.database
    current_ist = now_ist()
    current_utc = current_ist.astimezone(timezone.utc)
    lang_key = resolve_reply_lang(payload.text, payload.language)
    t_start = time.monotonic()

    with database.session() as session:
        members = session.query(FamilyMember).order_by(FamilyMember.id).all()
        family_names = [m.name for m in members]
        non_self_members = [m for m in members if not _is_self_member(m)]

        # 1. Deterministic pre-model guards: negation, two-task, unknown, vague (0ms)
        if is_negated(payload.text):
            return {
                "intent": "unclear",
                "person_name": None,
                "task": None,
                "remind_at_iso": None,
                "message_text": None,
                "reply_text": get_negation_reply(lang_key),
                "needs_clarification": False,
                "created": None,
                "mock": settings.sarvam_mock,
            }

        if has_multiple_tasks(payload.text):
            return {
                "intent": "unclear",
                "person_name": None,
                "task": None,
                "remind_at_iso": None,
                "message_text": None,
                "reply_text": get_two_task_reply(lang_key),
                "needs_clarification": True,
                "created": None,
                "mock": settings.sarvam_mock,
            }

        unknown_in_text = detect_unknown_person(payload.text, members)
        if unknown_in_text:
            reply = (
                get_no_family_reply(lang_key)
                if not non_self_members
                else get_unknown_person_reply(lang_key, unknown_in_text, family_names)
            )
            return {
                "intent": "unclear",
                "person_name": None,
                "task": None,
                "remind_at_iso": None,
                "message_text": None,
                "reply_text": reply,
                "needs_clarification": True,
                "created": None,
                "mock": settings.sarvam_mock,
            }

        if is_vague_request(payload.text):
            return {
                "intent": "unclear",
                "person_name": None,
                "task": None,
                "remind_at_iso": None,
                "message_text": None,
                "reply_text": get_clarify_reply(lang_key),
                "needs_clarification": True,
                "created": None,
                "mock": settings.sarvam_mock,
            }

        result, is_mock = await client.parse_intent(
            payload.text, payload.language, family_names, now=current_ist
        )

        # Empty-reply & echo guard: retry once only if reply_text is blank/whitespace
        # or if general_question echoes the user verbatim; fall back if still bad.
        is_empty = not result.reply_text.strip()
        is_echo = (
            result.intent == "general_question"
            and result.reply_text.strip() == payload.text.strip()
        )
        if is_empty or is_echo:
            retry_result, retry_mock = await client.parse_intent(
                payload.text, payload.language, family_names, now=current_ist
            )
            is_mock = is_mock or retry_mock
            retry_empty = not retry_result.reply_text.strip()
            retry_echo = (
                retry_result.intent == "general_question"
                and retry_result.reply_text.strip() == payload.text.strip()
            )
            if not retry_empty and not retry_echo:
                result = retry_result
            else:
                fallback = _reply_fallback(
                    lang_key,
                    retry_result.intent,
                    retry_result.needs_clarification or result.needs_clarification,
                )
                result = retry_result.model_copy(update={"reply_text": fallback})

        # Never invent a family member; only keep a matched DB member name.
        # Fall back to matching known aliases directly in the utterance (e.g. बाबांना -> Papa).
        matched = _match_member(members, result.person_name)
        if matched is None and result.intent in ("create_reminder", "send_message", "ask_last_called"):
            matched = match_member_in_text(payload.text, members)
        safe_person_name = matched.name if matched else None
        reply_text = result.reply_text
        needs_clarification = result.needs_clarification
        remind_at_iso = result.remind_at_iso
        created: dict | None = None

        if result.intent == "general_question":
            reply_text = strip_echo_prefix(reply_text, payload.text)
            if not reply_text.strip() or needs_language_fix(reply_text, lang_key):
                reply_text = get_echo_fallback(lang_key)

        if result.intent == "ask_last_called":
            if matched is not None:
                reply_text = _last_called_reply(matched, lang_key, current_utc)
                needs_clarification = False
            else:
                oldest = _oldest_family_member(members)
                if oldest is not None:
                    safe_person_name = oldest.name
                    reply_text = _recommend_call_reply(oldest, lang_key, current_utc)
                    needs_clarification = False
                else:
                    needs_clarification = True
                    reply_text = get_no_family_reply(lang_key)

        elif result.intent == "create_reminder":
            # Reject raw-sentence titles or hallucinated reminder when task is blank
            raw_task = (result.task or "").strip()
            if not non_self_members and ((result.person_name or "").strip() or matched is None):
                needs_clarification = True
                remind_at_iso = None
                safe_person_name = None
                reply_text = get_no_family_reply(lang_key)
            # Post-model guard: if model named a person who is NOT in DB, never save under Everyone!
            elif (result.person_name or "").strip() and matched is None:
                needs_clarification = True
                remind_at_iso = None
                safe_person_name = None
                reply_text = get_unknown_person_reply(
                    lang_key, result.person_name.strip(), family_names
                )
            elif not needs_clarification and remind_at_iso and raw_task:
                try:
                    due_dt = datetime.fromisoformat(remind_at_iso)
                    if due_dt.tzinfo is None:
                        due_dt = due_dt.replace(tzinfo=IST)
                except ValueError:
                    due_dt = None

                if due_dt is None:
                    needs_clarification = True
                    remind_at_iso = None
                    reply_text = get_invalid_time_reply(lang_key)
                else:
                    due_ist = due_dt.astimezone(IST)
                    # Deterministic IST date resolver: weekday names, next week,
                    # today/tomorrow/day-after, and explicit dates never get mis-resolved.
                    resolved_date = resolve_ist_date(payload.text, current_ist)
                    if resolved_date is not None:
                        due_ist = due_ist.replace(
                            year=resolved_date.year,
                            month=resolved_date.month,
                            day=resolved_date.day,
                        )
                        remind_at_iso = due_ist.isoformat()
                    elif (
                        _has_tomorrow_word(payload.text)
                        and due_ist.date() == current_ist.date()
                    ):
                        due_ist = due_ist + timedelta(days=1)
                        remind_at_iso = due_ist.isoformat()

                    if due_ist.astimezone(timezone.utc) <= current_utc:
                        needs_clarification = True
                        remind_at_iso = None
                        reply_text = get_past_time_reply(lang_key)
                    else:
                        reminder = Reminder(
                            title=raw_task,
                            person_id=matched.id if matched else None,
                            due_at=due_ist.astimezone(timezone.utc),
                        )
                        session.add(reminder)
                        session.commit()
                        created = {"type": "reminder", "id": reminder.id}
                        # Always repeat task + person + IST date/time in exact input language
                        reply_text = get_confirm_reminder_reply(
                            lang_key, raw_task, safe_person_name, due_ist
                        )
            else:
                needs_clarification = True
                remind_at_iso = None
                if not reply_text.strip() or looks_like_confirmation(reply_text) or needs_language_fix(reply_text, lang_key):
                    reply_text = get_clarify_reply(lang_key)

        elif result.intent == "send_message":
            if not non_self_members:
                needs_clarification = True
                safe_person_name = None
                reply_text = get_no_family_reply(lang_key)
            elif matched is None:
                needs_clarification = True
                if (result.person_name or "").strip():
                    reply_text = get_unknown_person_reply(
                        lang_key, result.person_name.strip(), family_names
                    )
                else:
                    names = ", ".join(family_names) if family_names else ""
                    if lang_key == "mr":
                        reply_text = (
                            f"हा संदेश कोणाला जतन करायचा आहे? कुटुंबात: {names}."
                            if names
                            else "हा संदेश कोणाला जतन करायचा आहे?"
                        )
                    elif lang_key == "en":
                        reply_text = (
                            f"Who should I save this message for? Family members: {names}."
                            if names
                            else "Who should I save this message for?"
                        )
                    else:
                        reply_text = (
                            f"यह संदेश किसके लिए सेव करना है? परिवार में: {names}।"
                            if names
                            else "यह संदेश किसके लिए सेव करना है?"
                        )
            elif not needs_clarification and (result.message_text or "").strip():
                msg_body = result.message_text.strip()
                msg_lang = _normalize_lang(resolve_reply_lang(msg_body, lang_key))
                message = Message(
                    person_id=matched.id,
                    body=msg_body,
                    language=msg_lang,
                    direction="out",
                    translated_text=None,
                    translated_from=None,
                )
                session.add(message)
                session.commit()
                created = {"type": "message", "id": message.id}
                # Translate in background so Mayura never blocks returning reply_text or TTS.
                if msg_lang in ("hi-IN", "mr-IN"):
                    background_tasks.add_task(
                        _translate_message_in_background,
                        database,
                        client,
                        message.id,
                        msg_body,
                        msg_lang,
                    )
                # Always confirm honestly as "saved (preview)" with recipient + snippet
                reply_text = get_confirm_message_saved_reply(lang_key, matched.name, msg_body)
            else:
                needs_clarification = True
                if not reply_text.strip() or looks_like_confirmation(reply_text) or needs_language_fix(reply_text, lang_key):
                    reply_text = get_clarify_reply(lang_key)

        # Final truthfulness + language + non-empty + no-echo guards across ALL intents
        if (
            (needs_clarification or (created is None and result.intent in ("create_reminder", "send_message")))
            and looks_like_confirmation(reply_text)
        ):
            reply_text = get_clarify_reply(lang_key)

        if not reply_text.strip() or reply_text.strip() == payload.text.strip():
            reply_text = _reply_fallback(lang_key, result.intent, needs_clarification)

        if result.intent != "ask_last_called" and needs_language_fix(reply_text, lang_key):
            reply_text = _reply_fallback(lang_key, result.intent, needs_clarification)

        elapsed_ms = int((time.monotonic() - t_start) * 1000)
        import logging
        logging.getLogger(__name__).info(
            "intent=%s lang=%s created=%s clarify=%s elapsed_ms=%s",
            result.intent,
            lang_key,
            bool(created),
            needs_clarification,
            elapsed_ms,
        )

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


@app.post("/api/translate")
async def translate(payload: TranslateRequest) -> dict:
    return await client.translate(
        payload.text, payload.source_language, payload.target_language
    )


def _guess_devanagari_lang(text: str) -> str | None:
    if not re.search(r"[\u0900-\u097F]", text):
        return None
    mr_markers = ("ळ", "आहे", "मला", "तुला", "माझा", "माझी", "तुझा", "नाही", "पाहिजे", "उद्या", "आई", "बाबा")
    if any(m in text for m in mr_markers):
        return "mr-IN"
    return "hi-IN"


@app.post("/api/messages/{message_id}/translate")
async def translate_existing_message(message_id: int, request: Request) -> dict:
    database: Database = request.app.state.database
    with database.session() as session:
        message = session.get(Message, message_id)
        if message is None:
            raise ApiProblem("message_not_found", "Message not found.", status=404)
        # Idempotent if already translated
        if message.translated_text:
            return message_out(message)
        source_lang = message.language
        if source_lang == "en-IN":
            guessed = _guess_devanagari_lang(message.body)
            if guessed is None:
                raise SarvamError(
                    code="translate_same_language",
                    message="This message is already in English.",
                    status=400,
                )
            source_lang = guessed
        tr = await client.translate(message.body, source_lang, "en-IN")
        message.translated_text = tr["translated_text"]
        message.translated_from = source_lang
        session.commit()
        return message_out(message)
