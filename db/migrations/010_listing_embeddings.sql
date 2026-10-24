-- The meaning of each ad's description as a list of numbers, for search by meaning.
-- Derived data: it can be deleted and recomputed at any time.

BEGIN;

CREATE TABLE listing_embeddings (
    listing_id  bigint      NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    -- Which model produced the numbers. Embeddings of different models cannot be compared,
    -- so every search names its model, and a second model can sit beside the first.
    model       text        NOT NULL,
    -- A fingerprint of the text that was embedded, to notice when the description changes
    text_hash   text        NOT NULL,
    -- No fixed length, because models differ in how many numbers they produce
    embedding   vector      NOT NULL,
    computed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (listing_id, model)
);

COMMIT;
