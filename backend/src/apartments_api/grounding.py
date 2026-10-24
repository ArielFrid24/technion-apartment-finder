"""Checking an answer against its sources: every number in it must come from somewhere.

A language model can write a believable price or walking time that no tool returned. This is
checked in code, with no second model: each number in the answer must appear in a tool
result of this request, in the conditions the agent searched with ("I took 'close' as
400 m"), or in the conversation itself (the student may have written "under 3,000").
Small whole numbers (0 to 10) are always allowed, since they are mostly counts ("here are
3") and room or floor numbers. A number may be rounded to the nearest whole
number ("12 minutes" for 12.4), and signs are ignored ("3% cheaper" for -3.2).

This catches invented numbers, not every false claim: "the ad mentions a quiet street" has
no number to check, and is left to the faithfulness evaluation.
"""

import re

# 3,500 or 3500 or 12.5, not part of a longer word such as an ad id with letters
NUMBER = re.compile(
    r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w])|(?<![\w.,])\d+(?:\.\d+)?(?![\w])"
)
ALWAYS_ALLOWED = 10


def numbers_in(text: str) -> set[float]:
    return {float(match.replace(",", "")) for match in NUMBER.findall(text)}


def _grounded(number: float, known: set[float]) -> bool:
    if number <= ALWAYS_ALLOWED and number == int(number):
        return True
    return any(abs(abs(value) - number) <= 0.5 for value in known)


def ungrounded_numbers(answer: str, known: set[float]) -> list[str]:
    """The numbers in the answer that no source supports, as written, in order."""
    found = []
    for match in NUMBER.findall(answer):
        if not _grounded(float(match.replace(",", "")), known) and match not in found:
            found.append(match)
    return found
