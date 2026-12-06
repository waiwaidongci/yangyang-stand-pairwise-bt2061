"""Transactional lending operations: fitting, re-planning and the loan state machine.

Every mutating operation takes the same transaction-scoped advisory lock, so
a re-plan and a sign-off can never interleave: whichever transaction commits
first wins, and the loser sees the moved contract and receives a 409.
"""
from psycopg.errors import UniqueViolation

from src.database import pool
from src.domain import lending
from src.domain.lending import InfeasibleSchedule
from src.errors import Problem
from src.models import audit, lending as store

# Distinct from the migration advisory lock (71928).
LOCK_KEY = 71929
DEFAULT_SHRINKAGE = 0.12


def _locked(conn):
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))


def _fit(conn, shrinkage=DEFAULT_SHRINKAGE):
    sections = store.section_map(conn)
    if not sections:
        raise Problem(404, "section_missing", "Register a section and its standard stand first.")
    votes = [
        {
            "section": row["section"], "left_stand": row["left_stand"],
            "right_stand": row["right_stand"], "left_wins": row["left_wins"],
        }
        for row in store.list_votes(conn)
    ]
    try:
        return lending.fit_sections(sections, votes, shrinkage)
    except ValueError as exc:
        raise Problem(422, "fit_failed", str(exc)) from None


def probability_report():
    with pool.connection() as conn:
        probabilities = _fit(conn)
    rows = [
        {"section": section, "stand_id": stand, "probability": probability}
        for section in sorted(probabilities)
        for stand, probability in sorted(probabilities[section].items())
    ]
    return {"shrinkage": DEFAULT_SHRINKAGE, "rows": rows}


def register_section(data, actor_id):
    with pool.connection() as conn:
        section = store.upsert_section(conn, data.section, data.standard_stand)
        audit.record(conn, actor_id, "lending.section.registered", f"lending-sections:{data.section}",
                     {"standard_stand": data.standard_stand})
    return section


def list_sections():
    with pool.connection() as conn:
        return store.list_sections(conn)


def add_votes(data, actor_id):
    with pool.connection() as conn:
        _locked(conn)
        known = store.section_map(conn)
        for vote in data.votes:
            if vote.section not in known:
                raise Problem(404, "section_missing", f"Unknown section {vote.section}.")
            if vote.left_stand == vote.right_stand:
                raise Problem(422, "same_stand_pair", "A ballot must compare two different stands.")
        created = store.insert_votes(conn, [vote.model_dump() for vote in data.votes], actor_id)
        audit.record(conn, actor_id, "lending.votes.recorded", "lending-votes",
                     {"count": len(created)})
    return created


def list_votes():
    with pool.connection() as conn:
        return store.list_votes(conn)


def register_session(data, actor_id):
    """A late-arriving extra session joins the same global re-plan."""
    with pool.connection() as conn:
        _locked(conn)
        if store.section_map(conn).get(data.section) is None:
            raise Problem(404, "section_missing", f"Unknown section {data.section}.")
        try:
            session = store.insert_session(conn, data.model_dump(), actor_id)
        except UniqueViolation:
            raise Problem(409, "session_exists", f"Session {data.event_id} is already registered.") from None
        # A promised session that cannot be served makes the whole insert roll back.
        plan = _replan(conn, actor_id, trigger="session_registered")
        audit.record(conn, actor_id, "lending.session.registered", f"lending-sessions:{data.event_id}",
                     {"time_slot": data.time_slot, "promised": data.promised,
                      "total_probability": plan["total_probability"]})
        return session, plan


def list_sessions():
    with pool.connection() as conn:
        return store.list_sessions(conn)


def replan(actor_id):
    """Re-optimise every provisional loan against the current data."""
    with pool.connection() as conn:
        _locked(conn)
        return _replan(conn, actor_id, trigger="manual_replan")


def _replan(conn, actor_id, trigger):
    probabilities = _fit(conn)
    sessions = [dict(row) for row in store.list_sessions(conn)]
    held = [
        (row["event_id"], row["time_slot"], row["stand_id"], row["probability"])
        for row in store.active_loans(conn, lock=True)
        if row["state"] == "held"
    ]
    try:
        result = lending.plan_schedule(sessions, probabilities, held)
    except InfeasibleSchedule as exc:
        raise Problem(422, "schedule_infeasible", str(exc)) from None

    store.supersede_provisional(conn)
    session_index = {row["event_id"]: row for row in sessions}
    assignments = []
    for event_id, stand_id, probability in result["assignments"]:
        if any(loan[0] == event_id for loan in held):
            continue
        session = session_index[event_id]
        assignments.append(
            store.insert_loan(conn, (event_id, stand_id, probability),
                              session["time_slot"], session["section"], actor_id)
        )
    audit.record(conn, actor_id, "lending.plan.replanned", "lending-loans",
                 {"trigger": trigger, "total_probability": result["total_probability"],
                  "unmatched_event_ids": result["unmatched_event_ids"],
                  "assignments": [
                      {"event_id": event_id, "stand_id": stand_id, "probability": probability}
                      for event_id, stand_id, probability in result["assignments"]
                  ]})
    return {
        "total_probability": result["total_probability"],
        "assignments": assignments,
        "unmatched_event_ids": result["unmatched_event_ids"],
    }


def collect(event_id, data, actor_id):
    """Sign for a provisional loan. Frozen afterwards until it is returned."""
    with pool.connection() as conn:
        _locked(conn)
        loan = store.active_loan_for_event(conn, event_id, lock=True)
        if loan is None:
            raise Problem(404, "loan_missing",
                          "No active loan exists for this session; re-plan before signing.")
        if loan["state"] != "provisional":
            raise Problem(409, "loan_already_held", f"Loan {loan['id']} was already signed for.")
        if data.expected_stand is not None and data.expected_stand != loan["stand_id"]:
            raise Problem(409, "stand_reassigned",
                          f"The stand for {event_id} is now {loan['stand_id']}, not {data.expected_stand}.")
        if data.expected_version is not None and data.expected_version != loan["version"]:
            raise Problem(409, "version_conflict",
                          f"Current loan version is {loan['version']}; refetch the contract first.")
        held = store.mark_held(conn, loan)
        audit.record(conn, actor_id, "lending.loan.held", f"lending-loans:{loan['id']}",
                     {"event_id": event_id, "stand_id": loan["stand_id"],
                      "time_slot": loan["time_slot"], "probability": loan["probability"]})
    return held


def give_back(event_id, actor_id):
    """Return a held stand; the original contract stays on record as returned."""
    with pool.connection() as conn:
        _locked(conn)
        loan = store.active_loan_for_event(conn, event_id, lock=True)
        if loan is None:
            raise Problem(404, "loan_missing", "No active loan exists for this session.")
        if loan["state"] != "held":
            raise Problem(409, "loan_not_held", "Only a signed-for loan can be returned.")
        returned = store.mark_returned(conn, loan)
        audit.record(conn, actor_id, "lending.loan.returned", f"lending-loans:{loan['id']}",
                     {"event_id": event_id, "stand_id": loan["stand_id"]})
    return returned


def list_loans():
    """Read back every contract: slot, stand and the probability frozen then."""
    with pool.connection() as conn:
        return store.list_loans(conn)


def current_plan():
    with pool.connection() as conn:
        loans = store.active_loans(conn)
        served = {loan["event_id"] for loan in loans}
        unmatched = sorted(
            row["event_id"] for row in store.list_sessions(conn)
            if row["event_id"] not in served
        )
        total = sum(loan["probability"] for loan in loans)
    return {
        "total_probability": round(total, 6),
        "assignments": loans,
        "unmatched_event_ids": unmatched,
    }
