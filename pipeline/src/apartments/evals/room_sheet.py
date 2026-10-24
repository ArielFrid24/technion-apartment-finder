"""The sheet for labelling ads as a whole flat or a room in a shared flat.

The source site has no field for a room in a shared flat, so such ads look like whole flats,
often at a price per person. Today a rule decides: a price per room under 500 means "not
stated". This sheet gives the labels to measure that rule, a text classifier and a language
model against.

The sample over-represents the hard cases on purpose, from four groups:
  flagged    every ad the current rule flags (price per room under 500)
  words      ads whose text mentions roommates or a room ("מתאים לשותפים" is a whole flat
             that allows roommates; "חדר בדירת שותפים" is a room)
  cheap      500 to 800 shekels per room: cheap enough to be a price per person
  random     the rest, at random, so the ordinary case is measured too
Ads of 1 or 2 rooms are left out: Israeli room counts include the living room, so they have
at most one bedroom and are whole flats (Ariel's rule, 2026-10-22; of 1,165 such ads one, a
2-room flat at a price "per roommate", reads otherwise).
Rows are shuffled, and the group of each row is kept in a separate file, so the person
labelling cannot tell why an ad was chosen. Scores are reported per group and re-weighted
to the whole population.

The sheet holds real ad text, so it is written to the git-ignored data/ folder.

Usage: uv run python -m apartments.evals.room_sheet
"""

import csv
import random
import re
from pathlib import Path

from apartments.db import connect

OUT = Path(__file__).parents[4] / "data" / "evals"
SHEET = OUT / "room_to_label.csv"
GROUPS = OUT / "room_groups.csv"
SIZES = {"flagged": None, "words": 60, "cheap": 30, "random": 32}  # None: all of them
ROOM_WORDS = re.compile(
    r"שותפ|חדר בדירה|חדר בדירת|חדר להשכרה|חדר פנוי|roommate|room in|shared", re.IGNORECASE
)
SEED = 20261022
# Fewer rooms than this is at most one bedroom: a whole flat, not sampled
MIN_ROOMS = 2.5


def group_of(price, rooms, description: str, flags: list[str]) -> str:
    if "price_per_room_low" in flags:
        return "flagged"
    if ROOM_WORDS.search(description):
        return "words"
    if price and rooms and 500 <= price / float(rooms) < 800:
        return "cheap"
    return "random"


def main() -> None:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, price, rooms::float, size_sqm, neighborhood, description, quality_flags "
            "FROM listings WHERE description IS NOT NULL "
            "AND (rooms IS NULL OR rooms >= %s) ORDER BY id",
            (MIN_ROOMS,),
        ).fetchall()
    by_group: dict[str, list] = {name: [] for name in SIZES}
    for row in rows:
        by_group[group_of(row[1], row[2], row[5], row[6] or [])].append(row)

    rng = random.Random(SEED)
    chosen = []
    for name, size in SIZES.items():
        members = by_group[name]
        picked = members if size is None else rng.sample(members, min(size, len(members)))
        chosen += [(name, row) for row in picked]
    rng.shuffle(chosen)

    OUT.mkdir(parents=True, exist_ok=True)
    with SHEET.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["id", "price", "rooms", "size_sqm", "neighborhood", "description", "label"]
        )
        for _, (lid, price, rooms, size, hood, text, _) in chosen:
            writer.writerow([lid, price, rooms, size, hood, " ".join(text.split()), ""])
    with GROUPS.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "group", "group_size"])
        for name, row in chosen:
            writer.writerow([row[0], name, len(by_group[name])])
    print(f"{len(chosen)} ads in {SHEET}")
    print(
        {name: f"{sum(g == name for g, _ in chosen)} of {len(m)}" for name, m in by_group.items()}
    )


if __name__ == "__main__":
    main()
