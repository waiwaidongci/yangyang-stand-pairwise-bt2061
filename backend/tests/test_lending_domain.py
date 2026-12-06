"""Unit tests for the spare-stand lending domain logic (no database needed)."""
import math

import pytest

from src.domain import lending
from src.domain.lending import InfeasibleSchedule


def test_standard_stand_has_half_probability_against_itself():
    votes = [
        ("std", "a", 1), ("a", "std", 0),
        ("std", "a", 1), ("a", "std", 1),
        ("a", "b", 1), ("b", "a", 0),
    ]
    fitted = lending.fit_section(["std", "a", "b"], votes, "std")
    assert fitted["std"] == 0.5
    assert 0.0 < fitted["b"] < fitted["a"] < 1.0


def test_reversed_ballot_reverses_the_probability_ordering():
    # Stand "a" always beats "b"; against the standard stand it splits evenly.
    votes = [("a", "b", 1)] * 6 + [("std", "a", 1), ("a", "std", 1)]
    fitted = lending.fit_section(["std", "a", "b"], votes, "std")
    assert fitted["a"] > fitted["std"] > fitted["b"]


def test_plan_slot_maximizes_total_probability():
    probabilities = {"s": {
        "stand-a": 0.9, "stand-b": 0.8, "stand-c": 0.3,
    }}
    events = [
        {"event_id": "e1", "section": "s", "promised": False},
        {"event_id": "e2", "section": "s", "promised": False},
    ]
    assignments, unmatched, total = lending.plan_slot(events, probabilities, set())
    chosen = {event: stand for event, stand, _ in assignments}
    assert chosen == {"e1": "stand-a", "e2": "stand-b"}
    assert unmatched == []
    assert total == pytest.approx(1.7, abs=1e-6)


def test_optional_event_stays_unmatched_when_no_stand_free():
    probabilities = {"s": {"stand-a": 0.7}}
    events = [
        {"event_id": "e1", "section": "s", "promised": False},
        {"event_id": "e2", "section": "s", "promised": False},
    ]
    assignments, unmatched, total = lending.plan_slot(events, probabilities, set())
    assert [row[0] for row in assignments] == ["e1"]
    assert unmatched == ["e2"]


def test_promised_event_must_be_served_even_if_optional_pays_more():
    probabilities = {"s": {"stand-a": 0.95}}
    events = [
        {"event_id": "optional", "section": "s", "promised": False},
        {"event_id": "promised", "section": "s", "promised": True},
    ]
    assignments, unmatched, _ = lending.plan_slot(events, probabilities, set())
    assert [(event, stand) for event, stand, _ in assignments] == [("promised", "stand-a")]
    assert unmatched == ["optional"]


def test_infeasible_when_promised_sessions_outnumber_stands():
    probabilities = {"s": {"stand-a": 0.9}}
    events = [
        {"event_id": "p1", "section": "s", "promised": True},
        {"event_id": "p2", "section": "s", "promised": True},
    ]
    with pytest.raises(InfeasibleSchedule):
        lending.plan_slot(events, probabilities, set())


def test_blocked_stand_is_excluded_and_promised_event_falls_back():
    probabilities = {"s": {"stand-a": 0.99, "stand-b": 0.51}}
    events = [{"event_id": "p1", "section": "s", "promised": True}]
    assignments, _, _ = lending.plan_slot(events, probabilities, {"stand-a"})
    assert assignments == [("p1", "stand-b", 0.51)]


def test_section_probabilities_are_looked_up_per_event_section():
    probabilities = {
        "alto": {"stand-a": 0.9, "stand-b": 0.2},
        "bass": {"stand-a": 0.1, "stand-b": 0.8},
    }
    events = [
        {"event_id": "alto-1", "section": "alto", "promised": True},
        {"event_id": "bass-1", "section": "bass", "promised": True},
    ]
    assignments, _, total = lending.plan_slot(events, probabilities, set())
    chosen = dict((event, stand) for event, stand, _ in assignments)
    assert chosen == {"alto-1": "stand-a", "bass-1": "stand-b"}
    assert total == pytest.approx(1.7, abs=1e-6)


def test_plan_schedule_keeps_held_loans_fixed_and_frees_returned_stands():
    probabilities = {"s": {"stand-a": 0.9, "stand-b": 0.4, "stand-c": 0.3}}
    sessions = [
        {"event_id": "e1", "section": "s", "time_slot": "t1", "promised": True},
        {"event_id": "e2", "section": "s", "time_slot": "t1", "promised": False},
        {"event_id": "e3", "section": "s", "time_slot": "t2", "promised": False},
    ]
    # e1 already signed for stand-b (a weaker stand) and it must stay frozen.
    held = [("e1", "t1", "stand-b", 0.4)]
    result = lending.plan_schedule(sessions, probabilities, held)
    chosen = dict((event, stand) for event, stand, _ in result["assignments"])
    assert chosen["e1"] == "stand-b"
    assert chosen["e2"] == "stand-a"
    # Other slots have no blocks: the same stand can serve another session.
    assert chosen["e3"] == "stand-a"
    # Frozen held loan keeps its original probability in the total.
    assert result["total_probability"] == pytest.approx(0.4 + 0.9 + 0.9, abs=1e-6)


def test_late_extra_session_takes_part_in_global_replan():
    probabilities = {"s": {"stand-a": 0.9, "stand-b": 0.6}}
    sessions = [
        {"event_id": "e1", "section": "s", "time_slot": "t1", "promised": False},
        {"event_id": "late", "section": "s", "time_slot": "t1", "promised": True},
    ]
    result = lending.plan_schedule(sessions, probabilities, held_loans=[])
    chosen = dict((event, stand) for event, stand, _ in result["assignments"])
    # Both stands are used; the promised late session must be among them.
    assert set(chosen.values()) == {"stand-a", "stand-b"}
    assert "late" in chosen
    assert result["total_probability"] == pytest.approx(1.5, abs=1e-6)
    assert result["unmatched_event_ids"] == []


def test_infeasible_schedule_reports_unservable_promised_session():
    probabilities = {"s": {"only": 0.5}}
    sessions = [
        {"event_id": "held-now", "section": "s", "time_slot": "t1", "promised": True},
        {"event_id": "new", "section": "s", "time_slot": "t1", "promised": True},
    ]
    held = [("held-now", "t1", "only", 0.5)]
    with pytest.raises(InfeasibleSchedule):
        lending.plan_schedule(sessions, probabilities, held)
