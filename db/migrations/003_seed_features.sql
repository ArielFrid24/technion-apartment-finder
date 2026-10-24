-- The first rows of the feature vocabulary. Each source maps its own names to these
-- in feature_aliases.
-- Adding a feature or a new source name later is a new row here, not a schema change.

BEGIN;

INSERT INTO features (key, label_he, label_en, description) VALUES
    ('parking',            'חניה',            'Parking',             'A parking space comes with the property'),
    ('elevator',           'מעלית',           'Elevator',            'The building has an elevator'),
    ('air_conditioning',   'מיזוג',           'Air conditioning',    'The property has air conditioning'),
    ('furnished',          'ריהוט',           'Furnished',           'Furniture is included'),
    ('balcony',            'מרפסת',           'Balcony',             'The property has a balcony'),
    ('pets_allowed',       'חיות מחמד',       'Pets allowed',        'The owner allows pets'),
    ('roommates_allowed',  'מתאים לשותפים',   'Roommates allowed',   'The owner accepts several tenants sharing the property'),
    ('renovated',          'משופץ',           'Renovated',           'The property has been renovated'),
    ('safe_room',          'ממ"ד',            'Safe room',           'A reinforced security room inside the property'),
    ('building_shelter',   'מקלט בבניין',     'Building shelter',    'A shared bomb shelter in the building'),
    ('floor_shelter',      'מקלט קומתי',      'Floor shelter',       'A shared reinforced room on the same floor'),
    ('solar_water_heater', 'דוד שמש',         'Solar water heater',  'Water is heated by a solar boiler'),
    ('tornado_ac',         'מזגן טורנדו',     'Tornado air conditioner', 'A Tornado-brand split air conditioner'),
    ('window_bars',        'סורגים',          'Window bars',         'Security bars on the windows'),
    ('storage_room',       'מחסן',            'Storage room',        'A storage room comes with the property'),
    ('accessible',         'גישה לנכים',      'Accessible',          'Accessible to people with disabilities'),
    ('kosher_kitchen',     'מטבח כשר',        'Kosher kitchen',      'The kitchen is kept kosher'),
    ('immediate_entrance', 'כניסה מיידית',    'Immediate entrance',  'The property is available to move into now');


COMMIT;
