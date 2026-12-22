-- The learning order of the swipe deck (apartments_api.deck, deck_model): for each swipe, the
-- chance the policy had of picking its card, and whether the card was a near miss (a flat
-- just outside one must-have). With the chance stored, another policy can later be judged on
-- the swipes already made.

BEGIN;

ALTER TABLE swipes
    ADD COLUMN propensity double precision CHECK (propensity BETWEEN 0 AND 1),
    ADD COLUMN near_miss  jsonb;

COMMIT;
