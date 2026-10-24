"""Build the listings table from a source's listing pages stored in raw_posts.

For each listing it takes the latest stored page, parses it with the source's parser and
saves the result. A listing that already exists is updated in place, so this can be run
again after a parser changes.
"""

from collections import Counter
from dataclasses import dataclass, field

import psycopg

from apartments.listing import Rejected, save_listing
from apartments.sources import SourceFormat

LATEST_PAGES = """
    SELECT DISTINCT ON (external_id) payload
    FROM raw_posts
    WHERE source = %s AND kind = 'listing_page'
    ORDER BY external_id, first_fetched_at DESC, id DESC
"""
# The first and last run in which each listing was on the site
SEEN = """
    SELECT s.external_id, min(r.started_at), max(r.started_at)
    FROM sightings s
    JOIN collection_runs r ON r.id = s.run_id
    WHERE s.source = %s
    GROUP BY s.external_id
"""
REMOVE_LISTING = """
    DELETE FROM listings
    WHERE id IN (SELECT listing_id FROM listing_sources WHERE source = %s AND external_id = %s)
"""


@dataclass
class BuildReport:
    pages: int = 0
    created: int = 0
    updated: int = 0
    removed: int = 0
    rejected: Counter[str] = field(default_factory=Counter)
    flags: Counter[str] = field(default_factory=Counter)
    unknown_features: Counter[str] = field(default_factory=Counter)

    def print(self) -> None:
        print(
            f"{self.pages} listing pages: {self.created} listings created, "
            f"{self.updated} updated, {self.removed} removed"
        )
        for title, counts in (
            ("rejected", self.rejected),
            ("quality flags", self.flags),
            ("feature names not in the vocabulary", self.unknown_features),
        ):
            print(f"{title}:")
            for name, count in counts.most_common():
                print(f"  {count:>5}  {name}")
            if not counts:
                print("  none")


def build(conn: psycopg.Connection, fmt: SourceFormat, source: str | None = None) -> BuildReport:
    """Parse the latest page of every listing of a source and save the results. Does not commit."""
    source = source or fmt.name
    report = BuildReport()
    feature_names = fmt.feature_names(conn)
    seen = {token: (first, last) for token, first, last in conn.execute(SEEN, (source,))}
    pages = [row[0] for row in conn.execute(LATEST_PAGES, (source,))]
    report.pages = len(pages)

    for page in pages:
        result = fmt.parse(page, feature_names, source)
        if isinstance(result, Rejected):
            report.rejected[result.reason] += 1
            # A listing built under older rules must not outlive its rejection
            report.removed += conn.execute(REMOVE_LISTING, (source, result.external_id)).rowcount
            continue
        if result.external_id not in seen:
            report.rejected["never sighted"] += 1
            continue
        _, is_new = save_listing(conn, result, *seen[result.external_id])
        report.created += is_new
        report.updated += not is_new
        report.flags.update(result.quality_flags)
        report.unknown_features.update(result.unknown_features)
    return report
