"""Section-wise Bradley–Terry fit and slot matching for spare stand lending.

Each choir section runs its own paired-comparison model.  The section's
standard stand is the zero reference, so every fitted probability answers the
same question: if this spare stand is paired with the section standard stand,
what is the probability the spare wins?
"""

from collections import defaultdict

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.optimize import minimize
from scipy.special import expit

from src.domain.numeric import number


class InfeasibleSchedule(Exception):
    """Raised when a promised session cannot be given a stand."""


def fit_section(stand_ids, votes, standard_stand, shrinkage=0.12):
    """Fit one section's BT scores from pairwise ballots.

    ``votes`` is an iterable of ``(left_stand, right_stand, left_wins)``.
    Returns ``{stand_id: probability_of_beating_standard_stand}`` for every
    stand ever seen in the section, including the standard stand itself.
    """
    stands = sorted(set(stand_ids))
    if standard_stand not in stands:
        raise ValueError("The section standard stand must appear in its ballots.")
    index = {stand: offset for offset, stand in enumerate(stands)}
    count = len(stands)
    positions = np.asarray([(index[left], index[right]) for left, right, _ in votes])
    observed = np.asarray([left_wins for _, _, left_wins in votes], dtype=float)
    left, right = positions.T

    def objective(scores):
        margin = scores[left] - scores[right]
        cost = np.sum(np.logaddexp(0.0, margin) - observed * margin)
        residual = expit(margin) - observed
        gradient = shrinkage * scores
        np.add.at(gradient, left, residual)
        np.add.at(gradient, right, -residual)
        return cost + 0.5 * shrinkage * np.sum(scores ** 2), gradient

    result = minimize(objective, np.zeros(count), jac=True, method="L-BFGS-B")
    if not result.success:
        raise ValueError("The paired comparison model could not reach a stable optimum.")
    coefficients = result.x - result.x.mean()
    standard_index = index[standard_stand]
    return {
        stand: number(expit(coefficients[offset] - coefficients[standard_index]))
        for offset, stand in enumerate(stands)
    }


def fit_sections(sections, votes, shrinkage=0.12):
    """Fit every section.

    ``sections`` maps ``section -> standard_stand`` and ``votes`` is a list of
    dicts carrying ``section, left_stand, right_stand, left_wins``.
    """
    grouped = defaultdict(list)
    members = defaultdict(set)
    for vote in votes:
        section = vote["section"]
        if section not in sections:
            raise ValueError(f"Unknown section {section!r} on comparison ballot.")
        grouped[section].append(
            (vote["left_stand"], vote["right_stand"], vote["left_wins"])
        )
        members[section].add(vote["left_stand"])
        members[section].add(vote["right_stand"])
    probabilities = {}
    for section, standard in sections.items():
        members[section].add(standard)
        probabilities[section] = fit_section(
            sorted(members[section]), grouped.get(section, ()), standard, shrinkage
        )
    return probabilities


def plan_slot(events, probabilities, blocked_stands):
    """Maximum-weight matching for one rehearsal time slot.

    ``events`` is a list of dicts with ``event_id, section, promised`` and
    ``probabilities`` maps ``section -> stand_id -> probability``.  Stands
    already held (signed for and not yet returned) arrive in
    ``blocked_stands``.

    Promised events must receive a stand; when that is impossible the slot is
    infeasible.  Optional events stay unmatched unless a stand is free.  Edge
    weights are the fitted probabilities of the event's own section.  Returns
    ``(assignments, unmatched_event_ids, total_probability)`` where each
    assignment is ``(event_id, stand_id, probability)``.
    """
    blocked = set(blocked_stands)
    stands = sorted({
        stand
        for event in events
        for stand in probabilities.get(event["section"], {})
        if stand not in blocked
    })
    # Promised events are ordered first and receive a hard feasibility edge.
    events = sorted(events, key=lambda event: (not event["promised"], event["event_id"]))
    required = [event for event in events if event["promised"]]
    if len(required) > len(stands):
        raise InfeasibleSchedule(
            "Not enough usable stands for every promised session in this slot."
        )

    rows = events
    n_rows, n_cols = len(rows), len(stands)
    size = max(n_rows, n_cols, 1)
    big = 1e9
    weight = np.zeros((size, size))
    for row, event in enumerate(rows):
        section_probabilities = probabilities.get(event["section"], {})
        for col, stand in enumerate(stands):
            probability = section_probabilities.get(stand)
            if probability is None:
                edge = -big
            else:
                # Tiny index term breaks ties deterministically without ever
                # overturning a real probability difference.
                edge = probability - 1e-9 * (row * n_cols + col)
            if event["promised"]:
                # A required event pushed onto a dummy column must never win.
                edge += big
            weight[row, col] = edge
    # Dummy rows and dummy columns stay neutral (weight zero).

    chosen_rows, chosen_cols = linear_sum_assignment(-weight)
    assignments = []
    matched_event_ids = set()
    for row, col in zip(chosen_rows, chosen_cols):
        if row >= n_rows or col >= n_cols:
            continue
        event = rows[row]
        stand = stands[col]
        probability = probabilities.get(event["section"], {}).get(stand)
        if probability is None:
            continue
        if not event["promised"] and weight[row, col] <= 0:
            # Optional event parked on a zero-value dummy-equivalent edge.
            continue
        assignments.append((event["event_id"], stand, probability))
        matched_event_ids.add(event["event_id"])

    unmatched = sorted(
        event["event_id"] for event in rows if event["event_id"] not in matched_event_ids
    )
    for event in required:
        if event["event_id"] not in matched_event_ids:
            raise InfeasibleSchedule(
                f"Promised session {event['event_id']} has no usable stand in this slot."
            )
    assignments.sort(key=lambda item: item[0])
    total = number(sum(item[2] for item in assignments))
    return assignments, unmatched, total


def plan_schedule(sessions, probabilities, held_loans):
    """Replan every slot at once while preserving signed-for loans.

    ``sessions`` is a list of dicts with ``event_id, section, time_slot,
    promised``; ``probabilities`` is the per-section fit output; ``held_loans``
    is a list of ``(event_id, time_slot, stand_id, probability)`` for loans in
    the ``held`` state, which are immutable and keep occupying their stand.

    Returns a dict with per-slot assignments, unmatched events and the total
    fitted probability across the whole schedule.
    """
    held_by_event = {loan[0]: loan for loan in held_loans}
    occupied = {(loan[1], loan[2]) for loan in held_loans}
    events_by_slot = defaultdict(list)
    for session in sessions:
        if session["event_id"] in held_by_event:
            continue
        events_by_slot[session["time_slot"]].append(session)

    assignments = [(loan[0], loan[2], loan[3]) for loan in held_loans]
    unmatched = []
    total = number(sum(loan[3] for loan in held_loans))

    for slot in sorted(events_by_slot):
        blocked = {stand for (occupied_slot, stand) in occupied if occupied_slot == slot}
        slot_assignments, slot_unmatched, slot_total = plan_slot(
            events_by_slot[slot], probabilities, blocked
        )
        for event_id, stand, probability in slot_assignments:
            assignments.append((event_id, stand, probability))
            occupied.add((slot, stand))
        unmatched.extend(slot_unmatched)
        total = number(total + slot_total)

    assignments.sort(key=lambda item: item[0])
    return {
        "assignments": assignments,
        "unmatched_event_ids": sorted(unmatched),
        "total_probability": total,
    }
