"""Removing contact details from ad text before it is sent to a language model.

Advertisers sometimes write a phone number into the description. The site links to the
original ad, so a student loses nothing, and a model never needs a phone number to answer.

Checked on 2,573 descriptions (2026-10-20): 10 phone numbers, written as 0501234567,
050-123-4567, 050-123-45-67, 05-0-1234567, or digit by digit with dashes; no email addresses.
"""

import re

# An Israeli number: 0 or +972, then 8 or 9 more digits with any spaces, dots or dashes
# between them. Not part of a longer run of digits.
PHONE = re.compile(r"(?<!\d)(?:\+972|972|0)(?:[\s.\-]*\d){8,9}(?!\d)")
EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
REMOVED = "[contact details removed]"


def remove_contacts(text: str | None) -> str | None:
    if text is None:
        return None
    return EMAIL.sub(REMOVED, PHONE.sub(REMOVED, text))
