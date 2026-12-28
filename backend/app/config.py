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
    seed_demo: bool = True


def get_settings() -> Settings:
    db_url = (os.getenv("DATABASE_URL") or "").strip() or "sqlite:///./parivaar.db"
    return Settings(
        sarvam_api_key=(os.getenv("SARVAM_API_KEY") or "").strip() or None,
        sarvam_mock=os.getenv("SARVAM_MOCK", "0") == "1",
        # Neon PostgreSQL in production; SQLite fallback for local dev/tests.
        database_url=db_url,
        cors_origins=[
            o.strip()
            for o in os.getenv(
                "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",")
            if o.strip()
        ],
        seed_demo=os.getenv("PARIVAAR_SEED_DEMO", "1") == "1",
    )
