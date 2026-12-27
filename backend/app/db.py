"""Database layer for Parivaar.

SQLite locally / in tests, PostgreSQL (Neon) in production via DATABASE_URL.
Tables are created and the default family is seeded lazily on first use, so
importing the app (e.g. in voice-only tests) never touches the disk.

Day 2 (Sarvam 105B intent) and Day 3 (Mayura translation) plug in on top of
these tables: intent parsing will create Reminder/Message rows, translation
will fill Message.body in the recipient's language.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class FamilyMember(Base):
    __tablename__ = "family_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    relation: Mapped[str] = mapped_column(String(40))
    language: Mapped[str] = mapped_column(String(10), default="hi-IN")
    last_talked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Reminder(Base):
    __tablename__ = "reminders"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("family_members.id", ondelete="SET NULL"), nullable=True
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(
        ForeignKey("family_members.id", ondelete="CASCADE")
    )
    body: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(10), default="hi-IN")
    direction: Mapped[str] = mapped_column(String(3), default="out")  # out | in
    translated_text: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    translated_from: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


def normalize_database_url(url: str) -> str:
    """Accept Neon/Heroku-style URLs and pin the psycopg driver."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Database:
    def __init__(self, url: str):
        url = normalize_database_url(url)
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True)
        if url.startswith("sqlite"):

            @event.listens_for(self.engine, "connect")
            def _enable_fk(dbapi_connection, _record):  # pragma: no cover - sqlite hook
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        self._initialized = False

    def session(self) -> Session:
        self._ensure_initialized()
        return self.session_factory()

    def _ensure_message_translation_columns(self) -> None:
        """Additive, idempotent migration for SQLite and PostgreSQL/Neon."""
        inspector = inspect(self.engine)
        if "messages" not in inspector.get_table_names():
            return
        existing = {col["name"] for col in inspector.get_columns("messages")}
        with self.engine.begin() as conn:
            if "translated_text" not in existing:
                conn.execute(text("ALTER TABLE messages ADD COLUMN translated_text TEXT"))
            if "translated_from" not in existing:
                conn.execute(
                    text("ALTER TABLE messages ADD COLUMN translated_from VARCHAR(10)")
                )

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        Base.metadata.create_all(self.engine)
        self._ensure_message_translation_columns()
        with self.session_factory() as session:
            if session.query(FamilyMember).count() == 0:
                now = utcnow()
                session.add_all(
                    [
                        FamilyMember(
                            name="Mummy",
                            relation="Mother",
                            language="hi-IN",
                            last_talked_at=now - timedelta(days=3),
                        ),
                        FamilyMember(
                            name="Papa",
                            relation="Father",
                            language="mr-IN",
                            last_talked_at=now - timedelta(days=1),
                        ),
                        FamilyMember(
                            name="Dadi",
                            relation="Grandmother",
                            language="hi-IN",
                            last_talked_at=now - timedelta(days=7),
                        ),
                        FamilyMember(
                            name="Jivhesh",
                            relation="You",
                            language="en-IN",
                            last_talked_at=now,
                        ),
                    ]
                )
                session.commit()
        self._initialized = True
