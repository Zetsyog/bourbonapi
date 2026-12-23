# SPDX-License-Identifier: AGPL-3.0-or-later
"""Download the open data and load it into Postgres.

Each run replaces all data in one transaction, so readers never see a partial
load. TRUNCATE locks the tables, so API requests wait while the new data is
written (a few seconds).
"""

import json
import logging
import zipfile
from dataclasses import astuple, dataclass, field, fields, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
import psycopg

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


@dataclass
class Dataset:
    groups: dict[str, Group] = field(default_factory=dict)
    deputies: dict[str, Deputy] = field(default_factory=dict)
    mandates: list[Mandate] = field(default_factory=list)
    memberships: list[GroupMembership] = field(default_factory=list)
    scrutins: list[Scrutin] = field(default_factory=list)
    votes: list[Vote] = field(default_factory=list)
    corrections: list[VoteCorrection] = field(default_factory=list)


def download(url: str, dest: Path) -> str | None:
    """Download url to dest. Returns the Last-Modified date as ISO 8601, if any."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    log.info("Downloading %s", url)
    with httpx.stream("GET", url, follow_redirects=True, timeout=120) as response:
        response.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in response.iter_bytes():
                f.write(chunk)
        last_modified = response.headers.get("last-modified")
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


def read_dataset(amo_zip: Path, scrutins_zip: Path, legislature: str) -> Dataset:
    data = Dataset()

    for doc in iter_json(amo_zip, "organe"):
        group = parse_group(doc, legislature)
        if group:
            data.groups[group.id] = group

    for doc in iter_json(amo_zip, "acteur"):
        actor = parse_actor(doc, legislature)
        if actor:
            data.deputies[actor.deputy.id] = actor.deputy
            data.mandates.extend(actor.mandates)
            data.memberships.extend(actor.memberships)

    for doc in iter_json(scrutins_zip, "json"):
        parsed = parse_scrutin(doc)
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


def load(conn: psycopg.Connection, data: Dataset, meta: dict[str, str]) -> None:
    with conn.transaction():
        conn.execute("TRUNCATE " + ", ".join(t for t, _, _ in reversed(TABLES)))
        for table, cls, attr in TABLES:
            rows = getattr(data, attr)
            if isinstance(rows, dict):
                rows = rows.values()
            columns = ", ".join(f.name for f in fields(cls))
            with conn.cursor().copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(astuple(row))
        for key, value in meta.items():
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (%s, %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (key, value),
            )
    conn.execute("ANALYZE")


def run(
    conn: psycopg.Connection,
    legislature: str,
    urls: dict[str, str],
    cache_dir: Path,
    offline: bool = False,
) -> Dataset:
    """Download (unless offline) and load the data. Zips are kept in cache_dir."""
    paths = {name: cache_dir / Path(url).name for name, url in urls.items()}
    meta = {"legislature": legislature}
    for name, url in urls.items():
        if offline:
            if not paths[name].exists():
                raise FileNotFoundError(paths[name])
            continue
        last_modified = download(url, paths[name])
        if last_modified:
            meta[f"source_{name}_updated_at"] = last_modified

    data = read_dataset(paths["amo"], paths["scrutins"], legislature)
    meta["ingested_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    if data.scrutins:
        meta["last_scrutin_date"] = max(s.date for s in data.scrutins).isoformat()
    load(conn, data, meta)
    return data
