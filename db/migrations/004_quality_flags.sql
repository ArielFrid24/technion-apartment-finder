-- Data quality tags on a listing, and one more feature.

BEGIN;

-- Short tags such as 'price_out_of_range' or 'sublet'. Empty means nothing was flagged.
ALTER TABLE listings ADD COLUMN quality_flags text[] NOT NULL DEFAULT '{}';

INSERT INTO features (key, label_he, label_en, description) VALUES
    ('security_door', 'דלת פנדור', 'Security door', 'A reinforced multi-lock entrance door');


COMMIT;
