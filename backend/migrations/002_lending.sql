-- Spare music-stand lending workflow: sections, comparison ballots,
-- rehearsal sessions and append-only loan contracts.

CREATE TABLE lending_sections (
    section text PRIMARY KEY,
    standard_stand text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE lending_votes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    section text NOT NULL REFERENCES lending_sections(section),
    left_stand text NOT NULL,
    right_stand text NOT NULL CHECK (left_stand <> right_stand),
    left_wins integer NOT NULL CHECK (left_wins IN (0, 1)),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX lending_votes_section ON lending_votes (section, id);

CREATE TABLE lending_sessions (
    event_id text PRIMARY KEY,
    section text NOT NULL REFERENCES lending_sections(section),
    time_slot text NOT NULL,
    promised boolean NOT NULL,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX lending_sessions_slot ON lending_sessions (time_slot, event_id);

CREATE TABLE lending_loans (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id text NOT NULL REFERENCES lending_sessions(event_id),
    time_slot text NOT NULL,
    stand_id text NOT NULL,
    section text NOT NULL,
    probability double precision NOT NULL CHECK (probability BETWEEN 0 AND 1),
    state text NOT NULL CHECK (state IN ('provisional','held','returned','superseded')),
    version integer NOT NULL DEFAULT 1,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    decided_at timestamptz NOT NULL DEFAULT now(),
    returned_at timestamptz
);
-- One active contract per session and per stand-in-slot.  Superseded rows
-- remain for the read-back history and never participate in these exclusions.
CREATE UNIQUE INDEX lending_loans_active_event
    ON lending_loans (event_id) WHERE state IN ('provisional','held');
CREATE UNIQUE INDEX lending_loans_active_stand_slot
    ON lending_loans (time_slot, stand_id) WHERE state IN ('provisional','held');
CREATE INDEX lending_loans_state ON lending_loans (state, time_slot, stand_id);
