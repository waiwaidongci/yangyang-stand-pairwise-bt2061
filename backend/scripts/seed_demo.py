"""Create the three local accounts and deterministic observations once."""
import json

from src.config import settings
from src.database import pool
from src.domain.contract import SAMPLE_FILE
from src.domain.fixture import sample_rows
from src.domain.lending_fixture import SECTIONS as LENDING_SECTIONS
from src.domain.lending_fixture import SESSIONS as LENDING_SESSIONS
from src.domain.lending_fixture import VOTES as LENDING_VOTES
from src.enums import Role
from src.models import datasets, users
from src.models import lending as lending_store
from src.schemas.datasets import DatasetInput
from src.schemas.lending import SessionInput, VoteInput
from src.security import password_digest
from src.services import lending as lending_service
from src.services.datasets import prepare


def seed_lending(conn):
    """Idempotently register sections, ballots and sessions, then plan loans."""
    if lending_store.list_sections(conn):
        return {"lending_sections": 0, "lending_sessions": 0}
    for section, standard in LENDING_SECTIONS.items():
        lending_store.upsert_section(conn, section, standard)
    lending_store.insert_votes(
        conn,
        [VoteInput(section=s, left_stand=l, right_stand=r, left_wins=w).model_dump()
         for s, l, r, w in LENDING_VOTES],
        None,
    )
    planned = 0
    for event_id, section, slot, promised in LENDING_SESSIONS:
        lending_store.insert_session(
            conn,
            SessionInput(event_id=event_id, section=section, time_slot=slot,
                         promised=promised).model_dump(),
            None,
        )
        planned += 1
    return {"lending_sections": len(LENDING_SECTIONS), "lending_sessions": planned}


def seed():
    if len(settings.demo_password) < 12:
        raise RuntimeError("Set DEMO_PASSWORD before seeding.")
    rows, checksum = prepare(DatasetInput(name=SAMPLE_FILE, rows=sample_rows()))
    with pool.connection() as conn:
        for role in Role:
            if users.by_username(conn, role.value) is None:
                users.insert(conn, role.value, role.value, password_digest(settings.demo_password))
        datasets.insert(conn, SAMPLE_FILE, checksum, rows, None)
        lending_summary = seed_lending(conn)
        if lending_summary["lending_sessions"]:
            plan = lending_service._replan(conn, None, trigger="demo_seed")
            lending_summary["lending_loans"] = len(plan["assignments"])
        counts = conn.execute(
            "SELECT (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM datasets) AS datasets"
        ).fetchone()
        counts.update(lending_summary)
        return counts


if __name__ == "__main__":
    pool.open(wait=True)
    try:
        print(json.dumps(seed()))
    finally:
        pool.close()
