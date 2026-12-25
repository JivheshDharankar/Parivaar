"""Sarvam AI client — Saaras v4 (STT) and Bulbul v4 Flash (TTS).

Verified against Sarvam docs on 2026-12-25:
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
"""

import base64
import io
import logging
import math
import struct
import wave

import httpx

from .config import Settings

logger = logging.getLogger(__name__)

API_BASE = "https://api.sarvam.ai"
STT_MODEL = "saaras:v4"
TTS_MODEL = "bulbul:v4-flash"
# Default persona voice for bulbul:v4-flash per docs; always pass explicitly.
TTS_SPEAKER = "shubh_enhi_ads"

MOCK_TRANSCRIPT = "मम्मी को कल सुबह ९ बजे दवाई याद दिलाना"
MOCK_LANGUAGE = "hi-IN"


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
