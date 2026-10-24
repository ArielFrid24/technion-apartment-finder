"""Removing contact details from ad text before it is sent to a language model.

The same rules as backend/src/apartments_api/privacy.py, which the agent uses; the two
projects are installed separately, so the few lines are kept in both, and a test checks
that the patterns stay identical.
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
