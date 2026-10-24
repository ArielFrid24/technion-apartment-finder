-- The fair-price model's output for each listing. Derived data, replaced on every run.

BEGIN;

CREATE TABLE price_estimates (
    listing_id    bigint      PRIMARY KEY REFERENCES listings (id) ON DELETE CASCADE,
    model_version text        NOT NULL,
    -- The range a flat like this usually rents for (10th to 90th percentile), and its middle
    low           integer     NOT NULL,
    mid           integer     NOT NULL,
    high          integer     NOT NULL,
    -- The asking price against the range. Empty when the ad gives no price.
    deal          text        CHECK (deal IN ('good_deal', 'fair', 'expensive')),
    -- The features that move this estimate most: [{"feature", "value", "effect_pct"}]
    reasons       jsonb       NOT NULL,
    computed_at   timestamptz NOT NULL DEFAULT now()
);

COMMIT;
