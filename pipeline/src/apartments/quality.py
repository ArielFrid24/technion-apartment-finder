"""Checks on every collection run: its numbers, and whether they look as usual.

After each update, the run's numbers are worked out from the evidence it stored (sightings,
page loads, status and price changes) and compared with the recent runs. A number outside
their usual range, or a run that breaks a fixed rule, is a warning, printed at the end of
the update and kept in run_metrics. Because everything comes from stored evidence, past
runs can be checked too, which gives the comparison a history from the first day.

"Usual" is the median of the previous RECENT completed runs, plus or minus SPREAD times their
median absolute deviation (a spread that one odd run cannot inflate), and never narrower
than a floor, so a run of near-identical numbers does not make every small change a warning.

Usage (from pipeline/):
  uv run python -m apartments.quality            check every run not yet checked; report the last
  uv run python -m apartments.quality --all      check every run again
"""

import statistics
import sys
from dataclasses import dataclass

import psycopg

from apartments.db import connect
from apartments.sources import live_source

RECENT = 7
MIN_HISTORY = 4
SPREAD = 3.0
# Below this many listings seen, compared with the usual, the sweep surely missed pages
MIN_SEEN_SHARE = 0.5

# metric: (what it means, the smallest half-width of the usual range, which way is a warning)
# "both" for numbers that are wrong either way; "high" or "low" where the other way is fine
# (fewer broken pages is good news; so is a faster run)
METRICS = {
    "listings_seen": ("listings on the site in this sweep", 60, "both"),
    "new_listings": ("listings seen for the first time", 15, "high"),
    "left": ("listings marked gone", 15, "high"),
    "came_back": ("listings back after being marked gone (a false gone)", 5, "high"),
    "price_changes": ("changes of advertised price", 10, "high"),
    "pages_not_found": ("listing pages that answered not found", 5, "high"),
    "pages_broken": ("listing pages in an unknown shape", 2, "high"),
    "pages_per_minute": ("speed of the run", 6, "low"),
}
# Shares of active listings with a field missing: only for the latest run, since the
# listings table holds only the present
SHARES = {
    "missing_price": "price IS NULL",
    "missing_location": "location IS NULL",
    "missing_rooms": "rooms IS NULL",
    "missing_text": "description IS NULL",
}
SHARE_FLOOR = 0.02


@dataclass
class Finding:
    metric: str
    value: float | None
    low: float | None
    high: float | None
    status: str  # ok, warn, learning
    note: str | None = None


def run_numbers(conn: psycopg.Connection, run_id: int) -> dict[str, float]:
    """A run's numbers, from the evidence it stored."""
    row = conn.execute(
        """
        SELECT
          (SELECT count(*) FROM sightings WHERE run_id = %(run)s),
          (SELECT count(*) FROM sightings s WHERE s.run_id = %(run)s AND NOT EXISTS (
              SELECT 1 FROM sightings e JOIN collection_runs r ON r.id = e.run_id
              WHERE e.source = s.source AND e.external_id = s.external_id
                AND r.started_at < (SELECT started_at FROM collection_runs WHERE id = %(run)s))),
          (SELECT count(*) FROM listing_history WHERE run_id = %(run)s
              AND field = 'status' AND new_value = 'gone'),
          (SELECT count(*) FROM listing_history WHERE run_id = %(run)s
              AND field = 'status' AND new_value = 'active'),
          (SELECT count(*) FROM listing_history WHERE run_id = %(run)s AND field = 'price'),
          (SELECT count(*) FROM page_fetches WHERE run_id = %(run)s AND outcome = 'not_found'),
          (SELECT count(*) FROM page_fetches WHERE run_id = %(run)s AND outcome = 'error'),
          (SELECT pages_loaded / greatest(extract(epoch FROM finished_at - started_at) / 60, 0.1)
             FROM collection_runs WHERE id = %(run)s)
        """,
        {"run": run_id},
    ).fetchone()
    return dict(zip(METRICS, [float(v) if v is not None else None for v in row], strict=True))


def present_shares(conn: psycopg.Connection) -> dict[str, float]:
    total = conn.execute("SELECT count(*) FROM listings WHERE status = 'active'").fetchone()[0]
    shares = {}
    for name, condition in SHARES.items():
        missing = conn.execute(
            f"SELECT count(*) FROM listings WHERE status = 'active' AND {condition}"
        ).fetchone()[0]
        shares[name] = missing / total if total else 0.0
    return shares


def usual_range(history: list[float], floor: float) -> tuple[float, float] | None:
    """The usual range of a number from earlier runs, or None if there are too few."""
    values = [v for v in history if v is not None]
    if len(values) < MIN_HISTORY:
        return None
    middle = statistics.median(values)
    spread = statistics.median(abs(v - middle) for v in values)
    half = max(SPREAD * spread * 1.4826, floor)  # 1.4826 makes the MAD comparable to a SD
    return middle - half, middle + half


def judge(value: float | None, history: list[float], floor: float, way: str = "both") -> Finding:
    usual = usual_range(history, floor)
    if value is None or usual is None:
        return Finding("", value, None, None, "learning")
    low, high = usual
    too_low = value < low and way in ("both", "low")
    too_high = value > high and way in ("both", "high")
    status = "warn" if too_low or too_high else "ok"
    return Finding("", value, round(max(low, 0), 2), round(high, 2), status)


def completed_before(conn: psycopg.Connection, run_id: int, source: str) -> list[int]:
    return [
        row[0]
        for row in conn.execute(
            """
            SELECT id FROM collection_runs
            WHERE source = %s AND sweep_completed
              AND started_at < (SELECT started_at FROM collection_runs WHERE id = %s)
            ORDER BY started_at DESC LIMIT %s
            """,
            (source, run_id, RECENT),
        )
    ]


def check_run(
    conn: psycopg.Connection, run_id: int, source: str | None = None, latest: bool = False
) -> list[Finding]:
    """Check one run against the runs before it; with latest, the present shares too."""
    source = source or live_source()
    numbers = run_numbers(conn, run_id)
    earlier = [run_numbers(conn, r) for r in completed_before(conn, run_id, source)]
    findings = []
    for metric, (_, floor, way) in METRICS.items():
        finding = judge(numbers[metric], [e[metric] for e in earlier], floor, way)
        finding.metric = metric
        findings.append(finding)

    sweep = conn.execute(
        "SELECT sweep_completed, status FROM collection_runs WHERE id = %s", (run_id,)
    ).fetchone()
    if not sweep[0]:
        findings.append(
            Finding("sweep_completed", 0, 1, 1, "warn", f"the sweep did not finish ({sweep[1]})")
        )
    seen = findings[0]
    if seen.status != "learning" and earlier:
        usual = statistics.median(e["listings_seen"] for e in earlier)
        if seen.value is not None and seen.value < MIN_SEEN_SHARE * usual:
            seen.status, seen.note = "warn", "under half the usual: pages were probably missed"

    if latest:
        for metric, share in present_shares(conn).items():
            status = "warn" if share > SHARE_FLOOR else "ok"
            findings.append(Finding(metric, round(share, 4), 0, SHARE_FLOOR, status))
    return findings


def store(conn: psycopg.Connection, run_id: int, findings: list[Finding]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO run_metrics (run_id, metric, value, typical_low, typical_high, status, note)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id, metric) DO UPDATE
            SET value = EXCLUDED.value, typical_low = EXCLUDED.typical_low,
                typical_high = EXCLUDED.typical_high, status = EXCLUDED.status,
                note = EXCLUDED.note, computed_at = now()
            """,
            [(run_id, f.metric, f.value, f.low, f.high, f.status, f.note) for f in findings],
        )


def _show(metric: str, value: float | None) -> str:
    if value is None:
        return "-"
    if metric in SHARES:
        return f"{value:.1%}"
    return f"{value:.1f}" if metric == "pages_per_minute" else f"{value:.0f}"


def report(run_id: int, findings: list[Finding]) -> str:
    warnings = [f for f in findings if f.status == "warn"]
    headline = f"{len(warnings)} WARNING(S)" if warnings else "all as usual"
    lines = [f"Checks on run {run_id}: {headline}"]
    for f in findings:
        mark = {"ok": "  ok  ", "warn": " WARN ", "learning": "  ..  "}[f.status]
        if f.low is None:
            usual = "too few runs to tell"
        else:
            usual = f"usual {_show(f.metric, f.low)} to {_show(f.metric, f.high)}"
        line = f"{mark} {f.metric:18} {_show(f.metric, f.value):>8}   {usual}"
        if f.note:
            line += f"   {f.note}"
        elif f.status == "warn" and f.metric in METRICS:
            line += f"   ({METRICS[f.metric][0]})"
        lines.append(line)
    return "\n".join(lines)


def check_all(conn: psycopg.Connection, source: str | None = None, again: bool = False) -> str:
    """Check the runs not yet checked (or all of them), and report on the latest."""
    source = source or live_source()
    runs = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM collection_runs WHERE source = %s AND status <> 'running' "
            "ORDER BY started_at",
            (source,),
        )
    ]
    if not runs:
        return "No collection runs yet."
    done = {row[0] for row in conn.execute("SELECT DISTINCT run_id FROM run_metrics")}
    findings: list[Finding] = []
    for run_id in runs:
        if again or run_id not in done or run_id == runs[-1]:
            findings = check_run(conn, run_id, source, latest=run_id == runs[-1])
            store(conn, run_id, findings)
    conn.commit()
    return report(runs[-1], findings or check_run(conn, runs[-1], source, latest=True))


def main() -> None:
    with connect() as conn:
        print(check_all(conn, again="--all" in sys.argv))


if __name__ == "__main__":
    main()
