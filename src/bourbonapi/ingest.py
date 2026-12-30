# SPDX-License-Identifier: AGPL-3.0-or-later
"""Download the open data and load it into Postgres.

Each run replaces all data in one transaction, so readers never see a partial
load. TRUNCATE locks the tables, so API requests wait while the new data is
written (a few seconds).
"""

import json
import logging
import time
import zipfile
from collections.abc import Collection, Iterable
from dataclasses import astuple, dataclass, field, fields, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
import psycopg

from .config import cache_name
from .parse import (
    Deputy,
    Group,
    GroupMembership,
    Mandate,
    Scrutin,
    Vote,
    VoteCorrection,
    parse_actor,
    parse_group,
    parse_scrutin,
)

log = logging.getLogger(__name__)

# Ids of the scrutins of the Congrès (VTCGR5L16V1), where the senators vote too.
CONGRES_SCRUTIN_PREFIX = "VTCGR"


@dataclass
class Dataset:
    groups: dict[str, Group] = field(default_factory=dict)
    deputies: dict[str, Deputy] = field(default_factory=dict)
    mandates: list[Mandate] = field(default_factory=list)
    memberships: list[GroupMembership] = field(default_factory=list)
    scrutins: list[Scrutin] = field(default_factory=list)
    votes: list[Vote] = field(default_factory=list)
    corrections: list[VoteCorrection] = field(default_factory=list)


# The server sometimes closes the connection in the middle of a download.
DOWNLOAD_ATTEMPTS = 4
DOWNLOAD_RETRY_DELAY = 10  # seconds, doubled after each failed attempt


class NotAZipError(Exception):
    """The server answered with something else than a zip, such as its maintenance page."""


def download(url: str, dest: Path) -> str | None:
    """Download url to dest, retrying on network errors.

    Returns the Last-Modified date as ISO 8601, if any.
    """
    delay = DOWNLOAD_RETRY_DELAY
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            return _download_once(url, dest)
        except httpx.TransportError as exc:
            if attempt == DOWNLOAD_ATTEMPTS:
                raise
            log.warning(
                "Download of %s failed (%s), retrying in %d s (attempt %d of %d)",
                url,
                exc,
                delay,
                attempt + 1,
                DOWNLOAD_ATTEMPTS,
            )
            time.sleep(delay)
            delay *= 2
    raise AssertionError("unreachable")


def _download_once(url: str, dest: Path) -> str | None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    log.info("Downloading %s", url)
    with httpx.stream("GET", url, follow_redirects=True, timeout=120) as response:
        response.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in response.iter_bytes():
                f.write(chunk)
        last_modified = response.headers.get("last-modified")
        content_type = response.headers.get("content-type", "unknown type")
    # During maintenance, the site answers every URL with an HTML page and status 200.
    # Check before replacing dest, to keep the previous download.
    if not zipfile.is_zipfile(tmp):
        tmp.unlink()
        raise NotAZipError(
            f"{url} returned {content_type} instead of a zip: the site may be under maintenance"
        )
    tmp.replace(dest)
    if last_modified:
        return parsedate_to_datetime(last_modified).astimezone(UTC).isoformat()
    return None


def iter_json(zip_path: Path, folder: str):
    """Parsed JSON of every .json file under folder/ in the zip, read without extracting."""
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            parts = name.split("/")
            if name.endswith(".json") and folder in parts[:-1]:
                with zf.open(name) as f:
                    yield json.load(f)


def read_dataset(
    amo_zip: Path, scrutins_zips: Iterable[Path], legislatures: Collection[str]
) -> Dataset:
    data = Dataset()

    for doc in iter_json(amo_zip, "organe"):
        group = parse_group(doc, legislatures)
        if group:
            data.groups[group.id] = group

    for doc in iter_json(amo_zip, "acteur"):
        actor = parse_actor(doc, legislatures)
        if actor:
            data.deputies[actor.deputy.id] = actor.deputy
            data.mandates.extend(actor.mandates)
            data.memberships.extend(actor.memberships)

    for scrutins_zip in scrutins_zips:
        for doc in iter_json(scrutins_zip, "json"):
            parsed = parse_scrutin(doc)
            # Not a vote of the Assemblée, and the senators are not in the AMO data.
            if parsed.scrutin.id.startswith(CONGRES_SCRUTIN_PREFIX):
                log.info("Skipping scrutin %s, not a vote of the Assemblée", parsed.scrutin.id)
                continue
            data.scrutins.append(parsed.scrutin)
            data.votes.extend(parsed.votes)
            data.corrections.extend(parsed.corrections)

    _fix_unknown_vote_groups(data)
    _add_missing_references(data)
    log.info(
        "Read %d groups, %d deputies, %d scrutins, %d votes",
        len(data.groups),
        len(data.deputies),
        len(data.scrutins),
        len(data.votes),
    )
    return data


def _fix_unknown_vote_groups(data: Dataset) -> None:
    """Some scrutin files give every group as "PO0". Use the deputy's group on that day instead."""
    dates = {s.id: s.date for s in data.scrutins}
    by_deputy: dict[str, list[GroupMembership]] = {}
    for m in data.memberships:
        by_deputy.setdefault(m.deputy_id, []).append(m)

    fixed = unresolved = 0
    for i, vote in enumerate(data.votes):
        if vote.group_id in data.groups:
            continue
        day = dates[vote.scrutin_id]
        group_id = next(
            (
                m.group_id
                for m in by_deputy.get(vote.deputy_id, [])
                if m.date_start <= day and (m.date_end is None or day <= m.date_end)
            ),
            None,
        )
        if group_id:
            data.votes[i] = replace(vote, group_id=group_id)
            fixed += 1
        else:
            unresolved += 1
    if fixed or unresolved:
        log.info("Votes with an unknown group: %d fixed, %d left as is", fixed, unresolved)


def _add_missing_references(data: Dataset) -> None:
    """Votes can refer to a deputy or group missing from the AMO files; keep them anyway."""
    for ref in {m.group_id for m in data.memberships} | {v.group_id for v in data.votes}:
        if ref not in data.groups:
            log.warning("Unknown group %s, adding a placeholder", ref)
            data.groups[ref] = Group(ref, ref, None, None, None, None)
    deputy_refs = {v.deputy_id for v in data.votes} | {c.deputy_id for c in data.corrections}
    for ref in deputy_refs:
        if ref not in data.deputies:
            log.warning("Unknown deputy %s, adding a placeholder", ref)
            data.deputies[ref] = Deputy(ref, None, "", ref, ref, None, None)


TABLES = [
    # (table, dataclass, attribute of Dataset), in foreign key order.
    ("groups", Group, "groups"),
    ("deputies", Deputy, "deputies"),
    ("mandates", Mandate, "mandates"),
    ("group_memberships", GroupMembership, "memberships"),
    ("scrutins", Scrutin, "scrutins"),
    ("votes", Vote, "votes"),
    ("vote_corrections", VoteCorrection, "corrections"),
]
# Computed from the tables above by compute_stats, in foreign key order.
STATS_TABLES = ["group_scrutin_stats", "group_member_stats"]

# Non-voters who preside: the president of the Assemblée (PAN) and of the sitting (PSE).
EXCUSED_CAUSES = ("PAN", "PSE")


def compute_stats(conn: psycopg.Connection) -> None:
    """Fill the statistics tables from the loaded data.

    A deputy counts in a group on the day of a scrutin if they held a seat and were a
    member of the group that day. If they voted, the group of their vote counts instead.
    """
    # The periods in which each deputy held a seat and belonged to a group. Seats can
    # overlap (a seat taken back after leaving the Government): they are merged. On the
    # day a membership gives way to the next, the next one counts.
    conn.execute(
        """
        CREATE TEMP TABLE tenure AS
        WITH membership AS (
            SELECT deputy_id, group_id, legislature, date_start,
                   least(date_end, lead(date_start) OVER w - 1) AS date_end
            FROM group_memberships
            WINDOW w AS (PARTITION BY deputy_id ORDER BY date_start, date_end NULLS LAST, id)
        ),
        seat AS (
            SELECT deputy_id, legislature,
                   range_agg(daterange(date_start, date_end, '[]')) AS held
            FROM mandates
            GROUP BY deputy_id, legislature
        )
        SELECT m.deputy_id, m.group_id, m.legislature, p.period
        FROM membership m
        JOIN seat s ON s.deputy_id = m.deputy_id AND s.legislature = m.legislature
        CROSS JOIN LATERAL unnest(
            s.held * datemultirange(daterange(m.date_start, m.date_end, '[]'))
        ) AS p(period)
        WHERE m.date_end IS NULL OR m.date_end >= m.date_start
        """
    )
    # Every vote, with the group the deputy is counted in from their tenure, if any.
    conn.execute(
        """
        CREATE TEMP TABLE cast_votes AS
        SELECT v.scrutin_id, s.legislature, v.deputy_id, v.group_id,
               t.group_id AS tenure_group_id,
               v.position = ANY(%(cast)s) AS voted,
               v.position = 'non_votant' AND v.cause = ANY(%(excused)s) AS excused,
               v.position
        FROM votes v
        JOIN scrutins s ON s.id = v.scrutin_id
        LEFT JOIN tenure t ON t.deputy_id = v.deputy_id AND t.legislature = s.legislature
              AND s.date <@ t.period
        """,
        {"cast": ["pour", "contre", "abstention"], "excused": list(EXCUSED_CAUSES)},
    )
    conn.execute(
        """
        INSERT INTO group_scrutin_stats
            (scrutin_id, group_id, legislature, seats, pour, contre, abstention,
             non_votant, excused, majority)
        WITH days AS (
            SELECT DISTINCT date, legislature FROM scrutins
        ),
        -- Members of each group in office on each day with a scrutin.
        in_office AS (
            SELECT d.date, d.legislature, t.group_id, count(*) AS n
            FROM days d
            JOIN tenure t ON t.legislature = d.legislature AND d.date <@ t.period
            GROUP BY d.date, d.legislature, t.group_id
        ),
        seated AS (
            SELECT s.id AS scrutin_id, o.group_id, o.n
            FROM scrutins s JOIN in_office o USING (date, legislature)
        ),
        -- Voters counted in a group by their tenure, to be counted in their vote's group.
        moved AS (
            SELECT scrutin_id, tenure_group_id AS group_id, count(*) AS n
            FROM cast_votes WHERE tenure_group_id IS NOT NULL
            GROUP BY scrutin_id, tenure_group_id
        ),
        counted AS (
            SELECT scrutin_id, group_id, count(*) AS n,
                   count(*) FILTER (WHERE position = 'pour') AS pour,
                   count(*) FILTER (WHERE position = 'contre') AS contre,
                   count(*) FILTER (WHERE position = 'abstention') AS abstention,
                   count(*) FILTER (WHERE position = 'non_votant') AS non_votant,
                   count(*) FILTER (WHERE excused) AS excused
            FROM cast_votes GROUP BY scrutin_id, group_id
        ),
        c AS (
            SELECT scrutin_id, group_id,
                   coalesce(seated.n, 0) - coalesce(moved.n, 0) + coalesce(counted.n, 0)
                       AS seats,
                   coalesce(pour, 0) AS pour, coalesce(contre, 0) AS contre,
                   coalesce(abstention, 0) AS abstention,
                   coalesce(non_votant, 0) AS non_votant, coalesce(excused, 0) AS excused
            FROM seated
            FULL JOIN counted USING (scrutin_id, group_id)
            LEFT JOIN moved USING (scrutin_id, group_id)
        )
        SELECT c.scrutin_id, c.group_id, s.legislature, c.seats, c.pour, c.contre,
               c.abstention, c.non_votant, c.excused,
               CASE
                   WHEN top = 0 OR (c.pour = top)::int + (c.contre = top)::int
                                   + (c.abstention = top)::int > 1 THEN NULL
                   WHEN c.pour = top THEN 'pour'
                   WHEN c.contre = top THEN 'contre'
                   ELSE 'abstention'
               END
        FROM c
        JOIN scrutins s ON s.id = c.scrutin_id
        CROSS JOIN LATERAL (SELECT greatest(c.pour, c.contre, c.abstention) AS top) t
        WHERE c.seats > 0
        """
    )
    conn.execute(
        """
        INSERT INTO group_member_stats (group_id, deputy_id, legislature, scrutins, voted, excused)
        WITH per_day AS (
            SELECT date, legislature, count(*) AS n FROM scrutins GROUP BY date, legislature
        ),
        seated AS (
            SELECT t.group_id, t.deputy_id, t.legislature, sum(d.n) AS n
            FROM tenure t
            JOIN per_day d ON d.legislature = t.legislature AND d.date <@ t.period
            GROUP BY t.group_id, t.deputy_id, t.legislature
        ),
        moved AS (
            SELECT tenure_group_id AS group_id, deputy_id, legislature, count(*) AS n
            FROM cast_votes WHERE tenure_group_id IS NOT NULL
            GROUP BY tenure_group_id, deputy_id, legislature
        ),
        counted AS (
            SELECT group_id, deputy_id, legislature, count(*) AS n,
                   count(*) FILTER (WHERE voted) AS voted,
                   count(*) FILTER (WHERE excused) AS excused
            FROM cast_votes GROUP BY group_id, deputy_id, legislature
        )
        SELECT group_id, deputy_id, legislature,
               coalesce(seated.n, 0) - coalesce(moved.n, 0) + coalesce(counted.n, 0),
               coalesce(voted, 0), coalesce(excused, 0)
        FROM seated
        FULL JOIN counted USING (group_id, deputy_id, legislature)
        LEFT JOIN moved USING (group_id, deputy_id, legislature)
        WHERE coalesce(seated.n, 0) - coalesce(moved.n, 0) + coalesce(counted.n, 0) > 0
        """
    )
    conn.execute("DROP TABLE tenure, cast_votes")


def load(conn: psycopg.Connection, data: Dataset, meta: dict[str, str]) -> None:
    with conn.transaction():
        tables = [*reversed(STATS_TABLES), *(t for t, _, _ in reversed(TABLES))]
        conn.execute("TRUNCATE " + ", ".join(tables))
        for table, cls, attr in TABLES:
            rows = getattr(data, attr)
            if isinstance(rows, dict):
                rows = rows.values()
            columns = ", ".join(f.name for f in fields(cls))
            with conn.cursor().copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(astuple(row))
        compute_stats(conn)
        # Keys from before several legislatures could be loaded.
        conn.execute("DELETE FROM meta WHERE key IN ('legislature', 'source_scrutins_updated_at')")
        for key, value in meta.items():
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (%s, %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (key, value),
            )
    conn.execute("ANALYZE")


def run(
    conn: psycopg.Connection,
    legislatures: Collection[str],
    urls: dict[str, str],
    cache_dir: Path,
    offline: bool = False,
) -> Dataset:
    """Download (unless offline) and load the data. Zips are kept in cache_dir.

    urls has the AMO file as "amo" and one scrutins file per legislature, as
    "scrutins_{legislature}".
    """
    legislatures = sorted(legislatures, key=int)
    paths = {name: cache_dir / cache_name(name, url) for name, url in urls.items()}
    meta = {"legislatures": ",".join(legislatures)}
    for name, url in urls.items():
        if offline:
            if not paths[name].exists():
                raise FileNotFoundError(paths[name])
            continue
        last_modified = download(url, paths[name])
        if last_modified:
            meta[f"source_{name}_updated_at"] = last_modified

    scrutins_zips = [paths[f"scrutins_{legislature}"] for legislature in legislatures]
    data = read_dataset(paths["amo"], scrutins_zips, legislatures)
    meta["ingested_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    if data.scrutins:
        meta["last_scrutin_date"] = max(s.date for s in data.scrutins).isoformat()
    load(conn, data, meta)
    return data
