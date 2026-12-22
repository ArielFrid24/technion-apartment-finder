-- The swipe deck: every flat a person swiped right (shortlist) or left (not for me).
--
-- One profile per install, so a flat is swiped at most once; undo deletes the row. Each row
-- also records how the deck chose the card (the policy, its score and place in the deck, and
-- the preferences at the time), so a later ranking can be judged on the swipes already made.

BEGIN;

CREATE TABLE swipes (
    id          bigserial PRIMARY KEY,
    listing_id  bigint NOT NULL UNIQUE REFERENCES listings (id) ON DELETE CASCADE,
    decision    text   NOT NULL CHECK (decision IN ('right', 'left')),
    -- Why a flat was swiped left, when the person says (price, location, looks, size, other)
    reason      text,
    -- The person's own note on a shortlisted flat
    note        text,
    -- Which ordering chose the card, for example fixed-1, and what it thought of it
    policy      text   NOT NULL,
    score       double precision,
    deck_rank   integer,
    pool_size   integer,
    preferences jsonb  NOT NULL,
    swiped_at   timestamptz NOT NULL DEFAULT now()
);

COMMIT;
