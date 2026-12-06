"""Deterministic demo data for the spare-stand lending workflow.

Two sections, three spare stands each (the section standard stand is the
zero reference), pairwise ballots and a handful of rehearsal sessions across
two time slots.
"""

SECTIONS = {
    "alto": "alto-std",
    "bass": "bass-std",
}

# (section, left_stand, right_stand, left_wins)
VOTES = [
    # alto: spare-a is strong, spare-b middling, spare-c weak
    ("alto", "alto-std", "alto-a", 0),
    ("alto", "alto-a", "alto-std", 1),
    ("alto", "alto-std", "alto-b", 1),
    ("alto", "alto-b", "alto-std", 0),
    ("alto", "alto-std", "alto-c", 1),
    ("alto", "alto-a", "alto-b", 1),
    ("alto", "alto-b", "alto-c", 1),
    ("alto", "alto-a", "alto-c", 1),
    # bass: spare-a and spare-b close, spare-c weak
    ("bass", "bass-std", "bass-a", 0),
    ("bass", "bass-a", "bass-std", 1),
    ("bass", "bass-std", "bass-b", 0),
    ("bass", "bass-b", "bass-std", 1),
    ("bass", "bass-std", "bass-c", 1),
    ("bass", "bass-a", "bass-b", 0),
    ("bass", "bass-b", "bass-c", 1),
    ("bass", "bass-a", "bass-c", 1),
]

# (event_id, section, time_slot, promised)
SESSIONS = [
    ("alto-rehearsal-1", "alto", "fri-1900", True),
    ("bass-rehearsal-1", "bass", "fri-1900", True),
    ("alto-rehearsal-2", "alto", "sat-1000", False),
    ("bass-rehearsal-2", "bass", "sat-1000", False),
    ("alto-extra", "alto", "fri-1900", False),
]
