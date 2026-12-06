"""PostgreSQL access for spare-stand lending tables."""


LOAN_COLUMNS = (
    "id, event_id, time_slot, stand_id, section, probability, state, version, "
    "created_at, decided_at, returned_at"
)


def upsert_section(conn, section, standard_stand):
    return conn.execute(
        """INSERT INTO lending_sections(section, standard_stand) VALUES (%s,%s)
        ON CONFLICT (section) DO UPDATE SET standard_stand = EXCLUDED.standard_stand
        RETURNING section, standard_stand, created_at""",
        (section, standard_stand),
    ).fetchone()


def list_sections(conn):
    return conn.execute(
        "SELECT section, standard_stand, created_at FROM lending_sections ORDER BY section"
    ).fetchall()


def section_map(conn):
    return {
        row["section"]: row["standard_stand"]
        for row in conn.execute("SELECT section, standard_stand FROM lending_sections")
    }


def insert_votes(conn, votes, actor_id):
    inserted = []
    for vote in votes:
        row = conn.execute(
            """INSERT INTO lending_votes(section, left_stand, right_stand, left_wins, created_by)
            VALUES (%s,%s,%s,%s,%s) RETURNING id, section, left_stand, right_stand, left_wins, created_at""",
            (vote["section"], vote["left_stand"], vote["right_stand"], vote["left_wins"], actor_id),
        ).fetchone()
        inserted.append(row)
    return inserted


def list_votes(conn):
    return conn.execute(
        "SELECT id, section, left_stand, right_stand, left_wins, created_at "
        "FROM lending_votes ORDER BY id"
    ).fetchall()


def insert_session(conn, session, actor_id):
    return conn.execute(
        """INSERT INTO lending_sessions(event_id, section, time_slot, promised, created_by)
        VALUES (%s,%s,%s,%s,%s)
        RETURNING event_id, section, time_slot, promised, created_at""",
        (
            session["event_id"], session["section"], session["time_slot"],
            session["promised"], actor_id,
        ),
    ).fetchone()


def list_sessions(conn):
    return conn.execute(
        "SELECT event_id, section, time_slot, promised, created_at "
        "FROM lending_sessions ORDER BY time_slot, event_id"
    ).fetchall()


def active_loans(conn, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT {LOAN_COLUMNS} FROM lending_loans "
        f"WHERE state IN ('provisional','held') ORDER BY id{suffix}"
    ).fetchall()


def list_loans(conn):
    return conn.execute(
        f"SELECT {LOAN_COLUMNS} FROM lending_loans ORDER BY id"
    ).fetchall()


def active_loan_for_event(conn, event_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT {LOAN_COLUMNS} FROM lending_loans "
        f"WHERE event_id=%s AND state IN ('provisional','held'){suffix}",
        (event_id,),
    ).fetchone()


def supersede_provisional(conn):
    """All provisional contracts give way to a fresh full re-plan."""
    return conn.execute(
        """UPDATE lending_loans SET state='superseded', decided_at=now()
        WHERE state='provisional' RETURNING id"""
    ).fetchall()


def insert_loan(conn, assignment, time_slot, section, actor_id):
    event_id, stand_id, probability = assignment
    return conn.execute(
        """INSERT INTO lending_loans(event_id, time_slot, stand_id, section, probability,
        state, version, created_by)
        VALUES (%s,%s,%s,%s,%s,'provisional',1,%s)
        RETURNING """ + LOAN_COLUMNS,
        (event_id, time_slot, stand_id, section, probability, actor_id),
    ).fetchone()


def mark_held(conn, loan):
    return conn.execute(
        """UPDATE lending_loans SET state='held', decided_at=now()
        WHERE id=%s AND state='provisional' RETURNING """ + LOAN_COLUMNS,
        (loan["id"],),
    ).fetchone()


def mark_returned(conn, loan):
    return conn.execute(
        """UPDATE lending_loans SET state='returned', decided_at=now(), returned_at=now()
        WHERE id=%s AND state='held' RETURNING """ + LOAN_COLUMNS,
        (loan["id"],),
    ).fetchone()
