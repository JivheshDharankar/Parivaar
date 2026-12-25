import os
from dataclasses import dataclass

from dotenv import load_dotenv

if os.getenv("PARIVAAR_DISABLE_DOTENV") != "1":
    load_dotenv()


@dataclass(frozen=True)
class Settings:
    sarvam_api_key: str | None
    sarvam_mock: bool
    database_url: str
    cors_origins: list[str]


def get_settings() -> Settings:
    return Settings(
        sarvam_api_key=os.getenv("SARVAM_API_KEY") or None,
        sarvam_mock=os.getenv("SARVAM_MOCK", "0") == "1",
        # Neon PostgreSQL in production; SQLite fallback for local dev/tests.
        database_url=os.getenv("DATABASE_URL", "sqlite:///./parivaar.db"),
        cors_origins=[
            o.strip()
            for o in os.getenv(
                "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",")
            if o.strip()
        ],
    )
