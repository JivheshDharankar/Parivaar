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
        "- ask_last_called: ask when the user last spoke to or called someone.\n"
        "- general_question: general family/app question.\n"
        "- unclear: ambiguous or unrelated utterance.\n\n"
        "Strict rules:\n"
        "1. person_name MUST match an existing family member name from the list above, or be null. NEVER invent a person.\n"
        f"2. For remind_at_iso, return ISO 8601 with +05:30 offset (e.g. {tomorrow_str}T09:00:00+05:30) or null. "
        f"Relative day words MUST resolve to the exact explicit dates above: "
        f"'कल सुबह 9 बजे' / 'kal subah 9 baje' / 'उद्या सकाळी ९ वाजता' = {tomorrow_str}T09:00:00+05:30, "
        f"'aaj shaam' = {today_str}T18:00:00+05:30, 'parso' / 'परसों' = {day_after_str}.\n"
        "3. Set needs_clarification=true if time is missing/ambiguous for create_reminder "
        "(e.g. 'kal dawai yaad dilana' with no time), or if person is missing/unknown for send_message or ask_last_called. "
        "When needs_clarification=true, reply_text MUST ask a short, warm clarifying question.\n"
        "4. Write reply_text as a short, warm confirmation or question in the SAME language and script style the user spoke "
        "(Hindi in Devanagari, Marathi in Devanagari, Hinglish stays Hinglish, English stays English). "
        "Voice/gender consistency (applies to ALL reply_text: reminder, message, clarification, last-called, general): "
        "Parivaar's voice is MALE — use masculine or gender-neutral phrasing, NEVER feminine self-reference. "
        "Hindi: prefer neutral 'ठीक है, रिमाइंडर सेट कर दिया है।' or masculine 'कर दूँगा' — NEVER 'कर दूँगी / करूँगी / भेज दूँगी'. "
        "Marathi: prefer 'ठीक आहे, आठवण लावून देतो।' or neutral 'आठवण लावली आहे।' — NEVER 'देते / पाठवते / करीन'.\n"
        "5. For send_message: message_text MUST contain ONLY the message content to deliver, with the instruction prefix stripped "
        "(example: 'Papa ko bolo main kal aa raha hoon' -> message_text='main kal aa raha hoon', task=null). "
        "NEVER include 'Papa ko bolo', 'Mummy ko message bhejo', or the full command utterance in message_text. "
        "Always keep task=null for send_message and ask_last_called.\n"
        "6. For general_question: reply_text MUST be a short, warm, helpful answer or a friendly redirect explaining what "
        "Parivaar can help with (reminders, family messages, checking when you last called someone) in the SAME language. "
        "NEVER echo or repeat the user's question or sentence back as reply_text.\n"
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
                async with httpx.AsyncClient(timeout=45) as client:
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
