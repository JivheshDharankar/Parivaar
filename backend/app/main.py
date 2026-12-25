from fastapi import FastAPI, File, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import get_settings
from .crud import ApiProblem, api_problem_handler, router as crud_router
from .db import Database
from .sarvam_client import SarvamClient, SarvamError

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
