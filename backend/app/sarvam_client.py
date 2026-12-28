"""Sarvam AI client — Saaras v4 (STT), Bulbul v4 Flash (TTS), and Sarvam 105B (Intent).

Verified against Sarvam docs on 2026-12-26:
- STT: POST https://api.sarvam.ai/speech-to-text (multipart/form-data),
  header `api-subscription-key`, model `saaras:v4`, mode `transcribe`,
  response {request_id, transcript, language_code, language_probability}.
  https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/rest-api
- TTS: POST https://api.sarvam.ai/text-to-speech (JSON),
  header `api-subscription-key`, model `bulbul:v4-flash`,
  body {text, language_code, model, speaker},
  response {request_id, audios: [base64 WAV]}.
  https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/rest-api
  https://docs.sarvam.ai/api-reference/text-to-speech/convert
- Intent: POST https://api.sarvam.ai/v2/chat/completions (JSON),
  header `api-subscription-key`, model `sarvam-105b`, temperature `0`,
  response_format `json_schema` (Structured Outputs).
  https://docs.sarvam.ai/api-reference/chat-completions-v2
"""

import base64
from datetime import datetime, timedelta
import io
import json
import logging
import math
import re
import struct
from typing import Literal
import wave
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ValidationError

from .config import Settings

logger = logging.getLogger(__name__)

API_BASE = "https://api.sarvam.ai"
STT_MODEL = "saaras:v4"
TTS_MODEL = "bulbul:v4-flash"
INTENT_MODEL = "sarvam-105b"
TRANSLATE_MODEL = "mayura:v1"
TRANSLATE_MODE = "modern-colloquial"
SUPPORTED_TRANSLATE_LANGS = ("hi-IN", "mr-IN", "en-IN")
MAX_TRANSLATE_CHARS = 1000
# Default persona voice for bulbul:v4-flash per docs; always pass explicitly.
TTS_SPEAKER = "shubh_enhi_ads"
IST = ZoneInfo("Asia/Kolkata")

MOCK_TRANSCRIPT = "मम्मी को कल सुबह ९ बजे दवाई याद दिलाना"
MOCK_LANGUAGE = "hi-IN"

IntentType = Literal[
    "create_reminder",
    "send_message",
    "ask_last_called",
    "general_question",
    "unclear",
]


class IntentResult(BaseModel):
    intent: IntentType
    person_name: str | None = None
    task: str | None = None
    remind_at_iso: str | None = None
    message_text: str | None = None
    reply_text: str
    needs_clarification: bool


INTENT_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "parivaar_intent",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "intent": {
                    "type": "string",
                    "enum": [
                        "create_reminder",
                        "send_message",
                        "ask_last_called",
                        "general_question",
                        "unclear",
                    ],
                },
                "person_name": {"type": ["string", "null"]},
                "task": {"type": ["string", "null"]},
                "remind_at_iso": {"type": ["string", "null"]},
                "message_text": {"type": ["string", "null"]},
                "reply_text": {"type": "string"},
                "needs_clarification": {"type": "boolean"},
            },
            "required": [
                "intent",
                "person_name",
                "task",
                "remind_at_iso",
                "message_text",
                "reply_text",
                "needs_clarification",
            ],
            "additionalProperties": False,
        },
    },
}


def now_ist() -> datetime:
    return datetime.now(IST)


def build_intent_system_prompt(now: datetime, family_names: list[str]) -> str:
    local_now = now.astimezone(IST)
    today_str = local_now.strftime("%Y-%m-%d")
    tomorrow_str = (local_now + timedelta(days=1)).strftime("%Y-%m-%d")
    day_after_str = (local_now + timedelta(days=2)).strftime("%Y-%m-%d")
    names_str = ", ".join(family_names) if family_names else "(none)"
    return (
        "You are Parivaar, a warm elder-first Indian family voice assistant.\n"
        f"Current date and time in Asia/Kolkata (IST, +05:30): "
        f"{local_now.strftime('%A, %Y-%m-%d %H:%M:%S+05:30')}.\n"
        f"Explicit date mapping (Asia/Kolkata):\n"
        f"- आज / aaj / today = {today_str}\n"
        f"- कल / kal / tomorrow / उद्या / udya = {tomorrow_str} (NEVER {today_str}!)\n"
        f"- परसों / parso / परवा / day after tomorrow = {day_after_str}\n"
        f"Existing family members in the database: {names_str}.\n"
        "Common aliases you may map ONLY if the corresponding member exists: "
        "Mummy/Mom/माँ/मम्मी/आई -> Mummy, Papa/Dad/पिता/पापा/बाबा -> Papa, "
        "Dadi/Grandmother/दादी/आजी -> Dadi.\n\n"
        "Understand Hindi (Devanagari), Marathi (Devanagari), Hinglish (Roman Hindi/Marathi), and English.\n"
        "Classify the user's utterance into exactly one intent:\n"
        "- create_reminder: set a reminder for a task and optional person.\n"
        "- send_message: send a message to a family member.\n"
        "- ask_last_called: ANY question about who to call today OR when the user last spoke to/called someone "
        "(ALWAYS ask_last_called, NEVER general_question). Examples: "
        "'आज कोणाला कॉल करायचा आहे?' (Marathi, person_name=null), "
        "'Aaj kise call karna hai?' (Hindi, person_name=null), "
        "'Who should I call today?' (English, person_name=null), "
        "'Mummy se last kab baat hui?' (Hindi, person_name='Mummy').\n"
        "- general_question: general family/app question (NEVER who-to-call or last-talked questions).\n"
        "- unclear: ambiguous or unrelated utterance.\n\n"
        "Strict rules:\n"
        "1. person_name MUST match an existing family member name from the list above, or be null. NEVER invent a person.\n"
        f"2. For remind_at_iso, return ISO 8601 with +05:30 offset (e.g. {tomorrow_str}T09:00:00+05:30) or null. "
        f"Relative day words MUST resolve to the exact explicit dates above: "
        f"'कल सुबह 9 बजे' / 'kal subah 9 baje' / 'उद्या सकाळी ९ वाजता' = {tomorrow_str}T09:00:00+05:30, "
        f"'aaj shaam' = {today_str}T18:00:00+05:30, 'parso' / 'परसों' = {day_after_str}.\n"
        "3. Set needs_clarification=true if time is missing/ambiguous for create_reminder "
        "(e.g. 'kal dawai yaad dilana' with no time), or if person is missing/unknown for send_message. "
        "For ask_last_called, leave needs_clarification=false even when person_name is null (the server picks the family member spoken to longest ago). "
        "When needs_clarification=true, reply_text MUST ask a short, warm clarifying question.\n"
        "4. REPLY LANGUAGE RULE (NO EXCEPTIONS): reply_text MUST match the input language — "
        "English input -> English reply (NEVER Hindi/Marathi), "
        "Marathi input -> Marathi (Devanagari) reply, "
        "Hindi or Hinglish input -> Hindi (Devanagari) reply (or matching Hinglish if user used Roman Hindi). "
        "Voice/gender consistency (applies to ALL reply_text: reminder, message, clarification, last-called, general): "
        "Parivaar's voice is MALE — use masculine or gender-neutral phrasing, NEVER feminine self-reference. "
        "Hindi: for create_reminder ONLY, prefer neutral 'ठीक है, रिमाइंडर सेट कर दिया है।' or masculine 'कर दूँगा' — NEVER 'कर दूँगी / करूँगी / भेज दूँगी'. "
        "Marathi: for create_reminder ONLY, prefer 'ठीक आहे, आठवण लावून देतो।' or neutral 'आठवण लावली आहे।' — NEVER 'देते / पाठवते / करीन'. "
        "NEVER use reminder-confirmation phrases for general_question or unclear.\n"
        "5. For send_message: message_text MUST contain ONLY the message content to deliver, with the instruction prefix stripped "
        "(example: 'Papa ko bolo main kal aa raha hoon' -> message_text='main kal aa raha hoon', task=null). "
        "NEVER include 'Papa ko bolo', 'Mummy ko message bhejo', or the full command utterance in message_text. "
        "Always keep task=null for send_message and ask_last_called.\n"
        "6. For general_question: reply like a warm, caring family member — react with genuine emotion, empathy, or light humour first, "
        "in 2-3 short sentences max, in the SAME language and script style the user spoke (Hindi in Devanagari, Marathi in Devanagari, "
        "Hinglish stays Hinglish, English stays English), using masculine or neutral self-reference only. "
        "When it feels natural, gently connect to family or a call (e.g., weather/heat -> ask if they drank water or spoke to Mummy/family; "
        "tired/sad/missed bus -> offer empathy and suggest talking to someone at home; happy news -> celebrate warmly and suggest sharing with family; "
        "missing someone — e.g. 'आईची आठवण येतेय' or 'yaad aa rahi hai' means missing a loved one, NOT setting a reminder — validate the warmth and gently suggest calling them). "
        "Do NOT force a family mention every time and NEVER sound like an advertisement. "
        "NEVER repeat or echo the user's sentence back as the reply. NEVER claim to do things Parivaar cannot do (no real phone calls or external messages).\n"
        "7. Never fabricate last-called dates; the server computes the exact fact for ask_last_called.\n"
        "8. Output ONLY valid JSON matching the strict schema."
    )


def _pick_existing_person(text_lower: str, family_names: list[str]) -> str | None:
    by_lower = {name.lower(): name for name in family_names}
    alias_groups = [
        ("Dadi", ["dadi", "grandma", "grandmother", "दादी", "आजीला", "आजी"]),
        ("Mummy", ["mummy", "mom", "माँ", "मम्मी", "आईला", "आई"]),
        ("Papa", ["papa", "dad", "पिता", "पापा", "बाबांना", "बाबा"]),
    ]

    def matches(alias: str) -> bool:
        if alias.isascii():
            return bool(re.search(rf"\b{re.escape(alias)}\b", text_lower))
        return alias in text_lower

    for canonical, aliases in alias_groups:
        target = by_lower.get(canonical.lower())
        if target and any(matches(a) for a in aliases):
            return target
    for name in family_names:
        if matches(name.lower()):
            return name
    return None


def _is_marathi(text: str, language: str) -> bool:
    if language.startswith("mr"):
        return True
    mr_markers = ("उद्या", "सकाळी", "वाजता", "आठवण", "औषधाची", "आईला", "बाबांना", "आज", "कधी", "बोलणं", "पाठव", "आजीला")
    return any(m in text for m in mr_markers)


def _mock_parse_intent(
    text: str, language: str, family_names: list[str], now: datetime
) -> IntentResult:
    """Deterministic local intent parser for SARVAM_MOCK=1 (no network calls)."""
    cleaned = text.strip()
    lower = cleaned.lower()
    # Convert Devanagari digits to ASCII for simple time parsing
    dev_digits = str.maketrans("०१२३४५६७८९", "0123456789")
    norm = lower.translate(dev_digits)
    person = _pick_existing_person(lower, family_names)
    marathi = _is_marathi(cleaned, language)
    local_now = now.astimezone(IST)

    # 1. ask_last_called
    if any(
        k in norm
        for k in ("last kab baat", "kab baat hui", "last called", "last spoke", "शेवटचं कधी बोलणं", "कधी बोललो", "who should i call")
    ):
        if person is None:
            reply = (
                "कोणाबद्दल विचारायचं आहे?"
                if marathi
                else "आप किसके बारे में पूछ रहे हैं?"
            )
            return IntentResult(
                intent="ask_last_called",
                person_name=None,
                task=None,
                remind_at_iso=None,
                message_text=None,
                reply_text=reply,
                needs_clarification=True,
            )
        reply = (
            f"{person} यांच्याशी शेवटचं बोलणं तपासत आहे."
            if marathi
            else f"{person} से आखिरी बार कब बात हुई, देख रहा हूँ।"
        )
        return IntentResult(
            intent="ask_last_called",
            person_name=person,
            task=None,
            remind_at_iso=None,
            message_text=None,
            reply_text=reply,
            needs_clarification=False,
        )

    # 2. send_message
    if any(k in norm for k in ("ko bolo", "ko message", "संदेश भेजो", "संदेश पाठव", "send a message", "tell ")):
        if person is None:
            reply = (
                "हा संदेश कोणाला पाठवायचा आहे?"
                if marathi
                else "यह संदेश किसे भेजना है?"
            )
            return IntentResult(
                intent="send_message",
                person_name=None,
                task=None,
                remind_at_iso=None,
                message_text=None,
                reply_text=reply,
                needs_clarification=True,
            )
        msg_body = cleaned
        for sep in ("ko bolo", "ko message bhejo", "संदेश भेजो —", "संदेश भेजो", "संदेश पाठव —", "संदेश पाठव"):
            if sep in lower:
                idx = lower.index(sep) + len(sep)
                candidate = cleaned[idx:].strip(" —-:,")
                if candidate:
                    msg_body = candidate
                break
        if msg_body.lower() == "main kal aa raha hoon":
            msg_body = "मैं कल आ रहा हूँ"
        reply = (
            f"{person} यांना संदेश पाठवला: “{msg_body}”."
            if marathi
            else f"{person} के लिए संदेश जोड़ दिया: “{msg_body}”।"
        )
        return IntentResult(
            intent="send_message",
            person_name=person,
            task=None,
            remind_at_iso=None,
            message_text=msg_body,
            reply_text=reply,
            needs_clarification=False,
        )

    # 3. create_reminder
    if any(
        k in norm
        for k in ("yaad dilana", "yaad dila", "remind", "रिमाइंडर", "आठवण कर", "औषधाची आठवण")
    ):
        # Determine day offset
        day_offset = 0
        if any(k in norm for k in ("parso", "परसों", "परवा")):
            day_offset = 2
        elif any(k in norm for k in ("kal", "कल", "उद्या", "tomorrow")):
            day_offset = 1
        elif any(k in norm for k in ("aaj", "आज", "today")):
            day_offset = 0

        # Parse hour if explicitly mentioned
        hour: int | None = None
        minute = 0
        m_time = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(baje|am|pm|वाजता|बजे)", norm)
        if m_time:
            hour = int(m_time.group(1))
            minute = int(m_time.group(2) or 0)
            mer = m_time.group(3)
            if mer == "pm" and hour < 12:
                hour += 12
            elif mer in ("baje", "बजे", "वाजता"):
                if any(k in norm for k in ("shaam", "शाम", "संध्याकाळी", "evening", "raat", "रात")) and hour < 12:
                    hour += 12
        elif any(k in norm for k in ("shaam", "शाम", "संध्याकाळी", "evening")):
            hour = 18

        # Task label
        if "औषध" in cleaned:
            task = "औषधाची आठवण"
        elif "dawai" in norm or "दवाई" in cleaned or "medicine" in norm:
            task = "दवाई याद दिलाना"
        else:
            task = cleaned

        if hour is None:
            reply = (
                "नक्की! पण किती वाजता आठवण करून द्यायची?"
                if marathi
                else "जी, किस समय याद दिलाना है? जैसे कल सुबह ९ बजे।"
            )
            return IntentResult(
                intent="create_reminder",
                person_name=person,
                task=task,
                remind_at_iso=None,
                message_text=None,
                reply_text=reply,
                needs_clarification=True,
            )

        target_dt = (local_now + timedelta(days=day_offset)).replace(
            hour=hour % 24, minute=minute, second=0, microsecond=0
        )
        remind_iso = target_dt.isoformat()
        if marathi:
            who = "आईला" if person == "Mummy" else (person or "तुम्हाला")
            reply = f"ठीक आहे! उद्या सकाळी {hour % 24} वाजता {who} {task} लावलं आहे."
        else:
            who = f"{person} के लिए " if person else ""
            reply = f"जी, {who}कल सुबह {hour % 24} बजे का रिमाइंडर लगा दिया है — {task}।"
        return IntentResult(
            intent="create_reminder",
            person_name=person,
            task=task,
            remind_at_iso=remind_iso,
            message_text=None,
            reply_text=reply,
            needs_clarification=False,
        )

    # 4. Fallback unclear
    reply = (
        "माफ करा, मी नीट ऐकू शकलो नाही. रिमाइंडर लावायचा आहे की संदेश पाठवायचा?"
        if marathi
        else "ठीक से समझ नहीं आया। क्या आप रिमाइंडर लगाना चाहते हैं या संदेश भेजना चाहते हैं?"
    )
    return IntentResult(
        intent="unclear",
        person_name=None,
        task=None,
        remind_at_iso=None,
        message_text=None,
        reply_text=reply,
        needs_clarification=True,
    )


_MOCK_TRANSLATIONS: dict[tuple[str, str, str], str] = {
    (
        "hi-IN",
        "en-IN",
        "मम्मी ने कहा है कि रविवार को घर पर पूजा है, तुम समय पर आ जाना",
    ): "Mom said there is a puja at home on Sunday, please come on time.",
    (
        "mr-IN",
        "en-IN",
        "आई म्हणाली की उद्या सकाळी लवकर फोन कर",
    ): "Mom said to call early tomorrow morning.",
    (
        "en-IN",
        "mr-IN",
        "I will reach home by Sunday evening, don't worry",
    ): "मी रविवार संध्याकाळपर्यंत घरी पोहोचेन, काळजी करू नका.",
    (
        "en-IN",
        "hi-IN",
        "Please take your medicine after dinner",
    ): "कृपया रात के खाने के बाद अपनी दवाई ले लेना।",
    (
        "hi-IN",
        "en-IN",
        "मैं कल आ रहा हूँ",
    ): "I am coming tomorrow.",
}


def _mock_translate(text: str, source_language: str, target_language: str) -> str:
    key = (source_language, target_language, text.strip())
    if key in _MOCK_TRANSLATIONS:
        return _MOCK_TRANSLATIONS[key]
    label = {"hi-IN": "Hindi", "mr-IN": "Marathi", "en-IN": "English"}[target_language]
    return f"[Mock {label} translation] {text.strip()}"


class SarvamError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status: int = 502,
        detail: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.detail = detail


def normalize_content_type(content_type: str | None) -> str:
    """Strip MIME parameters (e.g. ';codecs=opus') rejected by Sarvam STT."""
    if not content_type:
        return "audio/webm"
    return content_type.split(";", 1)[0].strip().lower() or "audio/webm"


def _mock_wav_base64(seconds: float = 0.6, sample_rate: int = 22050) -> str:
    """A short, soft two-tone chime as a WAV placeholder for mock mode."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        frames = b""
        for i in range(int(seconds * sample_rate)):
            t = i / sample_rate
            freq = 660 if t < seconds / 2 else 880
            envelope = 1.0 - (t / seconds) * 0.7
            sample = int(9000 * envelope * math.sin(2 * math.pi * freq * t))
            frames += struct.pack("<h", sample)
        wav.writeframes(frames)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class SarvamClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _require_key(self) -> str:
        if not self.settings.sarvam_api_key:
            raise SarvamError(
                code="missing_api_key",
                message=(
                    "SARVAM_API_KEY is not set on the server. Add it to "
                    "backend/.env, or set SARVAM_MOCK=1 to demo without a key."
                ),
                status=503,
            )
        return self.settings.sarvam_api_key

    async def transcribe(
        self, audio: bytes, filename: str, content_type: str
    ) -> dict:
        if self.settings.sarvam_mock:
            return {
                "transcript": MOCK_TRANSCRIPT,
                "language_code": MOCK_LANGUAGE,
                "mock": True,
            }
        key = self._require_key()
        mime_type = normalize_content_type(content_type)
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{API_BASE}/speech-to-text",
                headers={"api-subscription-key": key},
                files={"file": (filename, audio, mime_type)},
                data={"model": STT_MODEL, "mode": "transcribe"},
            )
        if resp.status_code != 200:
            detail = resp.text[:1000]
            logger.error(
                "Sarvam STT failed: status=%s content_type=%s body=%s",
                resp.status_code,
                mime_type,
                detail,
            )
            raise SarvamError(
                code="stt_failed",
                message=f"Saaras transcription failed ({resp.status_code}).",
                status=502,
                detail=detail,
            )
        data = resp.json()
        return {
            "transcript": data.get("transcript", ""),
            "language_code": data.get("language_code") or "hi-IN",
            "mock": False,
        }

    async def speak(self, text: str, language_code: str) -> dict:
        if self.settings.sarvam_mock:
            return {
                "audio_base64": _mock_wav_base64(),
                "audio_format": "wav",
                "mock": True,
            }
        key = self._require_key()
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{API_BASE}/text-to-speech",
                headers={"api-subscription-key": key},
                json={
                    "text": text,
                    "language_code": language_code,
                    "model": TTS_MODEL,
                    "speaker": TTS_SPEAKER,
                },
            )
        if resp.status_code != 200:
            detail = resp.text[:1000]
            logger.error(
                "Sarvam TTS failed: status=%s language_code=%s body=%s",
                resp.status_code,
                language_code,
                detail,
            )
            raise SarvamError(
                code="tts_failed",
                message=f"Bulbul speech synthesis failed ({resp.status_code}).",
                status=502,
                detail=detail,
            )
        data = resp.json()
        audios = data.get("audios") or []
        if not audios:
            raise SarvamError(
                code="tts_empty",
                message="Bulbul returned no audio.",
                status=502,
            )
        return {"audio_base64": audios[0], "audio_format": "wav", "mock": False}

    async def parse_intent(
        self,
        text: str,
        language: str,
        family_names: list[str],
        now: datetime | None = None,
    ) -> tuple[IntentResult, bool]:
        current = now or now_ist()
        if self.settings.sarvam_mock:
            return _mock_parse_intent(text, language, family_names, current), True

        key = self._require_key()
        system_prompt = build_intent_system_prompt(current, family_names)
        payload = {
            "model": INTENT_MODEL,
            "temperature": 0,
            "max_tokens": 1024,
            "reasoning_effort": None,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"[language={language}] {text}"},
            ],
            "response_format": INTENT_RESPONSE_FORMAT,
        }

        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    resp = await client.post(
                        f"{API_BASE}/v2/chat/completions",
                        headers={"api-subscription-key": key},
                        json=payload,
                    )
            except httpx.TimeoutException as exc:
                logger.error("Sarvam 105B intent timed out (attempt=%s)", attempt + 1)
                raise SarvamError(
                    code="intent_timeout",
                    message="Intent understanding timed out. Please try again.",
                    status=504,
                ) from exc
            except httpx.HTTPError as exc:
                logger.error("Sarvam 105B intent network error (attempt=%s)", attempt + 1)
                raise SarvamError(
                    code="intent_failed",
                    message="Intent understanding failed due to a network error.",
                    status=502,
                ) from exc

            if resp.status_code != 200:
                logger.error(
                    "Sarvam 105B intent failed: status=%s attempt=%s",
                    resp.status_code,
                    attempt + 1,
                )
                raise SarvamError(
                    code="intent_failed",
                    message=f"Sarvam 105B intent failed ({resp.status_code}).",
                    status=502,
                    detail=resp.text[:1000],
                )

            try:
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                parsed = json.loads(content) if isinstance(content, str) else content
                return IntentResult.model_validate(parsed), False
            except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
                last_exc = exc
                logger.warning(
                    "Sarvam 105B invalid structured output: status=%s attempt=%s",
                    resp.status_code,
                    attempt + 1,
                )
                continue

        raise SarvamError(
            code="intent_invalid_response",
            message="Could not understand the assistant response.",
            status=502,
            detail=str(last_exc)[:500] if last_exc else None,
        )

    async def translate(
        self, text: str, source_language: str, target_language: str
    ) -> dict:
        cleaned = (text or "").strip()
        if not cleaned:
            raise SarvamError(
                code="translate_empty_input",
                message="Please enter text to translate.",
                status=400,
            )
        if len(cleaned) > MAX_TRANSLATE_CHARS:
            raise SarvamError(
                code="translate_too_long",
                message=f"Text must be {MAX_TRANSLATE_CHARS} characters or fewer.",
                status=400,
            )
        if (
            source_language not in SUPPORTED_TRANSLATE_LANGS
            or target_language not in SUPPORTED_TRANSLATE_LANGS
        ):
            raise SarvamError(
                code="translate_unsupported_language",
                message="Only hi-IN, mr-IN, and en-IN are supported for translation.",
                status=400,
            )
        if source_language == target_language:
            raise SarvamError(
                code="translate_same_language",
                message="Source and target languages must be different.",
                status=400,
            )

        if self.settings.sarvam_mock:
            return {
                "translated_text": _mock_translate(
                    cleaned, source_language, target_language
                ),
                "source_language": source_language,
                "target_language": target_language,
                "mock": True,
            }

        key = self._require_key()

        def _leftover_english_words(s: str) -> int:
            allowed = {"mummy", "papa", "dadi", "jivhesh", "am", "pm", "ist", "tv", "ok", "wi", "fi"}
            words = re.findall(r"[A-Za-z]{2,}", s or "")
            return sum(1 for w in words if w.lower() not in allowed)

        _WEEKDAY_TIME_RE = re.compile(
            r"(?:"
            r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|"
            r"सोमवार|मंगलवार|मंगळवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार|"
            r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*(?:am|pm)\b|बजे|वाजता"
            r")",
            re.IGNORECASE,
        )

        def _is_gibberish_or_hallucinated(candidate: str, source: str) -> bool:
            if not candidate or "\ufffd" in candidate:
                return True
            if not re.search(r"[A-Za-z\u0900-\u097F]", candidate):
                return True
            # Repeated nonsense word 4+ times in a row
            if re.search(r"(\b\w+\b)(?:\s+\1){3,}", candidate, re.IGNORECASE):
                return True
            # Hallucinated weekday/time fragment not present in source text
            src_hits = {h.lower() for h in _WEEKDAY_TIME_RE.findall(source)}
            out_hits = {h.lower() for h in _WEEKDAY_TIME_RE.findall(candidate)}
            # Allow simple equivalent translation when source already had ANY weekday/time cue
            if out_hits and not src_hits:
                return True
            return False

        async def _call_translate(mode: str) -> str:
            payload = {
                "input": cleaned,
                "source_language_code": source_language,
                "target_language_code": target_language,
                "model": TRANSLATE_MODEL,
                "mode": mode,
                "speaker_gender": "Male",
            }
            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    resp = await client.post(
                        f"{API_BASE}/translate",
                        headers={"api-subscription-key": key},
                        json=payload,
                    )
            except httpx.TimeoutException as exc:
                logger.error("Sarvam Mayura translate timed out (mode=%s)", mode)
                raise SarvamError(
                    code="translate_timeout",
                    message="Translation timed out. Please try again.",
                    status=504,
                ) from exc
            except httpx.HTTPError as exc:
                logger.error("Sarvam Mayura translate network error (mode=%s)", mode)
                raise SarvamError(
                    code="translate_failed",
                    message="Translation failed due to a network error.",
                    status=502,
                ) from exc

            if resp.status_code != 200:
                logger.error(
                    "Sarvam Mayura translate failed: status=%s mode=%s",
                    resp.status_code,
                    mode,
                )
                raise SarvamError(
                    code="translate_failed",
                    message=f"Mayura translation failed ({resp.status_code}).",
                    status=502,
                    detail=resp.text[:1000],
                )

            try:
                data = resp.json()
                translated_val = (data.get("translated_text") or "").strip()
            except ValueError as exc:
                logger.error("Sarvam Mayura translate returned invalid JSON (mode=%s)", mode)
                raise SarvamError(
                    code="translate_invalid_response",
                    message="Translation service returned an invalid response.",
                    status=502,
                ) from exc

            if not translated_val:
                raise SarvamError(
                    code="translate_empty",
                    message="Mayura returned an empty translation.",
                    status=502,
                )
            return translated_val

        translated = await _call_translate(TRANSLATE_MODE)

        # Retry with formal mode if modern-colloquial hallucinates weekday/time fragments,
        # produces gibberish, or leaves English words behind on en -> hi/mr.
        bad_initial = _is_gibberish_or_hallucinated(translated, cleaned)
        leftover_en = (
            source_language == "en-IN"
            and target_language in ("hi-IN", "mr-IN")
            and _leftover_english_words(translated) >= 1
        )
        if bad_initial or leftover_en:
            try:
                formal = await _call_translate("formal")
                bad_formal = _is_gibberish_or_hallucinated(formal, cleaned)
                if bad_initial:
                    if not bad_formal:
                        translated = formal
                    else:
                        raise SarvamError(
                            code="translate_bad_output",
                            message="Could not produce a reliable translation. Showing original text.",
                            status=502,
                        )
                elif not bad_formal and _leftover_english_words(formal) < _leftover_english_words(translated):
                    translated = formal
            except SarvamError as exc:
                if exc.code == "translate_bad_output" or bad_initial:
                    raise SarvamError(
                        code="translate_bad_output",
                        message="Could not produce a reliable translation. Showing original text.",
                        status=502,
                    ) from exc

        if _is_gibberish_or_hallucinated(translated, cleaned):
            raise SarvamError(
                code="translate_bad_output",
                message="Could not produce a reliable translation. Showing original text.",
                status=502,
            )

        return {
            "translated_text": translated,
            "source_language": source_language,
            "target_language": target_language,
            "mock": False,
        }
