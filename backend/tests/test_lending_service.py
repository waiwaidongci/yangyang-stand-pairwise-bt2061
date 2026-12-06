"""Service-level tests for the loan state machine using in-memory fakes.

These exercise the transactional sequencing (advisory lock, provisional ->
held -> returned, re-plan supersession) without a running PostgreSQL.
"""
from contextlib import contextmanager

import pytest

from src.errors import Problem
from src.schemas.lending import CollectInput, SessionInput
from src.services import lending
from src.models import lending as store


class FakeConn:
    def __init__(self):
        self.lock_calls = []

    def execute(self, sql, args=()):
        if "pg_advisory_xact_lock" in sql:
            self.lock_calls.append(args[0])
            return None
        raise AssertionError(f"unexpected raw SQL in fake conn: {sql}")


@pytest.fixture
def harness(monkeypatch):
    conn = FakeConn()
    state = {"sections": {}, "votes": [], "sessions": {}, "loans": {}, "next_loan_id": 1, "audit": []}

    @contextmanager
    def fake_connection():
        yield conn

    monkeypatch.setattr(lending.pool, "connection", fake_connection)
    monkeypatch.setattr(store, "section_map", lambda c: dict(state["sections"]))
    monkeypatch.setattr(store, "list_votes", lambda c: list(state["votes"]))
    monkeypatch.setattr(store, "list_sessions", lambda c: list(state["sessions"].values()))

    def fake_active_loans(c, lock=False):
        return [loan for loan in state["loans"].values()
                if loan["state"] in ("provisional", "held")]

    def fake_active_for_event(c, event_id, lock=False):
        return next(
            (loan for loan in state["loans"].values()
             if loan["event_id"] == event_id and loan["state"] in ("provisional", "held")),
            None,
        )

    def fake_supersede(c):
        for loan in state["loans"].values():
            if loan["state"] == "provisional":
                loan["state"] = "superseded"

    def fake_insert_loan(c, assignment, time_slot, section, actor_id):
        event_id, stand_id, probability = assignment
        loan = {
            "id": state["next_loan_id"], "event_id": event_id, "time_slot": time_slot,
            "stand_id": stand_id, "section": section, "probability": probability,
            "state": "provisional", "version": 1,
        }
        state["next_loan_id"] += 1
        state["loans"][loan["id"]] = loan
        return loan

    def fake_insert_session(c, payload, actor_id):
        if payload["event_id"] in state["sessions"]:
            from psycopg.errors import UniqueViolation
            raise UniqueViolation("duplicate")
        session = dict(payload)
        state["sessions"][session["event_id"]] = session
        return session

    monkeypatch.setattr(store, "active_loans", fake_active_loans)
    monkeypatch.setattr(store, "active_loan_for_event", fake_active_for_event)
    monkeypatch.setattr(store, "supersede_provisional", fake_supersede)
    monkeypatch.setattr(store, "insert_loan", fake_insert_loan)
    monkeypatch.setattr(store, "insert_session", fake_insert_session)
    monkeypatch.setattr(
        store, "mark_held",
        lambda c, loan: state["loans"][loan["id"]].update(state="held") or state["loans"][loan["id"]],
    )
    monkeypatch.setattr(
        store, "mark_returned",
        lambda c, loan: state["loans"][loan["id"]].update(state="returned") or state["loans"][loan["id"]],
    )
    monkeypatch.setattr(lending.audit, "record",
                        lambda c, actor, action, resource, details: state["audit"].append(action))

    state["sections"]["s"] = "std"
    state["votes"] = [
        {"section": "s", "left_stand": "std", "right_stand": "a", "left_wins": 0},
        {"section": "s", "left_stand": "a", "right_stand": "std", "left_wins": 1},
        {"section": "s", "left_stand": "a", "right_stand": "b", "left_wins": 1},
    ]
    return state, conn


def _session(event_id, promised=False, slot="t1"):
    return SessionInput(event_id=event_id, section="s", time_slot=slot, promised=promised)


def test_registering_a_session_takes_the_advisory_lock_and_plans(harness):
    state, conn = harness
    session, plan = lending.register_session(_session("e1"), actor_id="u1")
    assert conn.lock_calls == [lending.LOCK_KEY]
    assert len(plan["assignments"]) == 1
    assert plan["assignments"][0]["state"] == "provisional"
    assert "lending.session.registered" in state["audit"]


def test_collect_freezes_a_provisional_loan_and_double_collect_conflicts(harness):
    _state, conn = harness
    lending.register_session(_session("e1"), actor_id="u1")
    held = lending.collect("e1", CollectInput(), actor_id="u2")
    assert held["state"] == "held"
    # Every mutation serialises on the same lock.
    assert all(key == lending.LOCK_KEY for key in conn.lock_calls)
    with pytest.raises(Problem) as exc:
        lending.collect("e1", CollectInput(), actor_id="u2")
    assert exc.value.status == 409
    assert exc.value.code == "loan_already_held"


def test_stale_expected_stand_is_rejected_when_reassigned(harness):
    state, _conn = harness
    # Two sessions, one stand: the re-plan picks one; pretend the client cached another.
    lending.register_session(_session("p1", promised=True), actor_id="u1")
    lending.register_session(_session("p2", promised=True, slot="t2"), actor_id="u1")
    with pytest.raises(Problem) as exc:
        lending.collect("p1", CollectInput(expected_stand="stand-never"), actor_id="u2")
    assert exc.value.code == "stand_reassigned"


def test_replan_supersedes_provisional_but_keeps_held_loans(harness):
    state, _conn = harness
    lending.register_session(_session("e1"), actor_id="u1")
    lending.register_session(_session("e2", slot="t2"), actor_id="u1")
    lending.collect("e1", CollectInput(), actor_id="u2")
    held_stand = next(loan for loan in state["loans"].values()
                      if loan["event_id"] == "e1" and loan["state"] == "held")["stand_id"]

    plan = lending.replan(actor_id="u1")
    # The held loan is untouched and its stand stays fixed for that slot.
    held_after = [loan for loan in state["loans"].values() if loan["state"] == "held"]
    assert len(held_after) == 1
    assert held_after[0]["stand_id"] == held_stand
    # e2 still has a fresh provisional contract.
    assert any(loan["event_id"] == "e2" and loan["state"] == "provisional"
               for loan in plan["assignments"])
    # History is append-only: superseded rows remain for read-back.
    assert any(loan["state"] == "superseded" for loan in state["loans"].values())


def test_return_releases_a_held_loan(harness):
    harness
    lending.register_session(_session("e1"), actor_id="u1")
    lending.collect("e1", CollectInput(), actor_id="u2")
    returned = lending.give_back("e1", actor_id="u2")
    assert returned["state"] == "returned"
    with pytest.raises(Problem) as exc:
        lending.give_back("e1", actor_id="u2")
    assert exc.value.code == "loan_missing"


def test_infeasible_promised_session_raises_and_caller_can_roll_back(harness, monkeypatch):
    state, _conn = harness
    # The section fit knows three stands (std, a, b); a fourth promised session
    # in the same slot cannot be served.
    for index in range(3):
        lending.register_session(_session(f"p{index}", promised=True), actor_id="u1")

    def boom(c, payload, actor_id):
        session = dict(payload)
        state["sessions"][session["event_id"]] = session
        return session

    monkeypatch.setattr(store, "insert_session", boom)
    with pytest.raises(Problem) as exc:
        lending.register_session(_session("p3", promised=True), actor_id="u1")
    assert exc.value.code == "schedule_infeasible"
