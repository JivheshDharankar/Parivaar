"""Idempotent, relative-time demo seeding for Parivaar.

Safety guarantees:
- On normal startup (`PARIVAAR_SEED_DEMO=1`, default), each table is seeded
  ONLY when that table is completely empty (`count == 0`). Restarting against
  a production database with real rows never wipes or duplicates anything.
- All reminder due times are computed relative to `now` in Asia/Kolkata (IST)
  and guaranteed to be in the future at seed time.
- Wiping/resetting demo data NEVER runs automatically; use the explicit CLI:
      python -m app.seed --confirm-reset-demo
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .db import AppMeta, Database, FamilyMember, Message, Reminder

IST = timezone(timedelta(hours=5, minutes=30))


def _next_ist_slot(now_utc: datetime, *, day_offset: int, hour: int, minute: int = 0) -> datetime:
    """Return a future UTC datetime matching the given IST day offset and clock time."""
    local_now = now_utc.astimezone(IST)
    target = (local_now + timedelta(days=day_offset)).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if target <= local_now:
        target = target + timedelta(days=1)
    return target.astimezone(timezone.utc)


def seed_demo_data(
    session: Session,
    *,
    now: datetime | None = None,
    include_demo_items: bool = True,
) -> dict[str, int]:
    """Idempotently seed family members, and optionally demo reminders & messages.

    Returns counts of rows inserted per table.
    """
    current_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    inserted = {"family_members": 0, "reminders": 0, "messages": 0}

    # Check persistent sentinel so deleting seed members/reminders/messages never
    # resurrects them on backend restart. Only explicit reset clears this flag.
    seeded_flag = session.get(AppMeta, "demo_seeded")
    if seeded_flag is not None and seeded_flag.value == "1":
        return inserted

    has_existing_family = session.query(FamilyMember).count() > 0
    if has_existing_family:
        # Legacy DB already initialized with family rows: mark sentinel without
        # resurrecting or injecting demo rows into real user data.
        if seeded_flag is None:
            session.add(AppMeta(key="demo_seeded", value="1"))
        else:
            seeded_flag.value = "1"
        session.commit()
        return inserted

    if session.query(FamilyMember).count() == 0:
        session.add_all(
            [
                FamilyMember(
                    name="Mummy",
                    relation="Mother",
                    language="hi-IN",
                    last_talked_at=current_utc - timedelta(days=3),
                ),
                FamilyMember(
                    name="Papa",
                    relation="Father",
                    language="mr-IN",
                    last_talked_at=current_utc - timedelta(days=1),
                ),
                FamilyMember(
                    name="Dadi",
                    relation="Grandmother",
                    language="hi-IN",
                    last_talked_at=current_utc - timedelta(days=7),
                ),
                FamilyMember(
                    name="Jivhesh",
                    relation="You",
                    language="en-IN",
                    last_talked_at=current_utc,
                ),
            ]
        )
        session.commit()
        inserted["family_members"] = 4

    if not include_demo_items:
        # Mark sentinel only when demo items were explicitly omitted? No — if tests
        # use seed_demo=False they may call seed_demo_data(include_demo_items=True)
        # directly, so keep sentinel unset here when include_demo_items=False.
        return inserted

    members = {m.name: m for m in session.query(FamilyMember).all()}
    mummy = members.get("Mummy")
    papa = members.get("Papa")
    dadi = members.get("Dadi")

    if session.query(Reminder).count() == 0:
        reminders = [
            Reminder(
                title="मम्मी को दवाई याद दिलाना",
                person_id=mummy.id if mummy else None,
                due_at=_next_ist_slot(current_utc, day_offset=0, hour=19, minute=30),
                done=False,
            ),
            Reminder(
                title="बाबांसोबत संध्याकाळी फिरायला जाणे",
                person_id=papa.id if papa else None,
                due_at=_next_ist_slot(current_utc, day_offset=1, hour=18, minute=0),
                done=False,
            ),
            Reminder(
                title="दादी के साथ वीडियो कॉल",
                person_id=dadi.id if dadi else None,
                due_at=_next_ist_slot(current_utc, day_offset=2, hour=11, minute=0),
                done=False,
            ),
        ]
        session.add_all(reminders)
        session.commit()
        inserted["reminders"] = len(reminders)

    if session.query(Message).count() == 0 and (mummy or papa or dadi):
        messages: list[Message] = []
        if mummy:
            messages.append(
                Message(
                    person_id=mummy.id,
                    body="बेटा, खाना समय पर खा लेना। रविवार को घर कब आ रहे हो?",
                    language="hi-IN",
                    direction="in",
                    translated_text="Son, eat your meals on time. When are you coming home on Sunday?",
                    translated_from="hi-IN",
                    created_at=current_utc - timedelta(hours=5),
                )
            )
        if papa:
            messages.append(
                Message(
                    person_id=papa.id,
                    body="मी उद्या सकाळी फिरायला जाणार आहे. तुझी तब्येत कशी आहे?",
                    language="mr-IN",
                    direction="in",
                    translated_text="I am going for a walk tomorrow morning. How is your health?",
                    translated_from="mr-IN",
                    created_at=current_utc - timedelta(hours=3),
                )
            )
        if dadi:
            messages.append(
                Message(
                    person_id=dadi.id,
                    body="दादी, प्रणाम! रविवार को मैं कॉल करूँगा। अपना ध्यान रखना।",
                    language="hi-IN",
                    direction="out",
                    translated_text="Grandma, namaste! I will call on Sunday. Take care of yourself.",
                    translated_from="hi-IN",
                    created_at=current_utc - timedelta(hours=1),
                )
            )
        if messages:
            session.add_all(messages)
            session.commit()
            inserted["messages"] = len(messages)

    flag = session.get(AppMeta, "demo_seeded")
    if flag is None:
        session.add(AppMeta(key="demo_seeded", value="1"))
    else:
        flag.value = "1"
    session.commit()
    return inserted


def reset_demo_database(database: Database, *, confirm: bool = False) -> dict[str, int]:
    """Explicit demo-only reset. Refuses to run unless confirm=True."""
    if not confirm:
        raise ValueError("Refusing to reset database without confirm=True.")
    database._ensure_initialized()
    with database.session_factory() as session:
        session.query(Message).delete()
        session.query(Reminder).delete()
        session.query(FamilyMember).delete()
        session.query(AppMeta).filter(AppMeta.key == "demo_seeded").delete()
        session.commit()
        return seed_demo_data(session, include_demo_items=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Parivaar demo seed utility")
    parser.add_argument(
        "--confirm-reset-demo",
        action="store_true",
        help="Explicitly wipe all rows and re-seed clean relative-time demo data.",
    )
    args = parser.parse_args()
    if not args.confirm_reset_demo:
        raise SystemExit(
            "No action taken. Pass --confirm-reset-demo to reset demo data explicitly."
        )
    from .config import get_settings

    settings = get_settings()
    db = Database(settings.database_url, seed_demo=False)
    inserted = reset_demo_database(db, confirm=True)
    print(
        f"Demo reset complete: family={inserted['family_members']}, "
        f"reminders={inserted['reminders']}, messages={inserted['messages']}"
    )


if __name__ == "__main__":
    main()
