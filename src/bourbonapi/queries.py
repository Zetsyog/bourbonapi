# SPDX-License-Identifier: AGPL-3.0-or-later
"""SQL queries shared by the API and the web pages. Every function returns plain dicts."""

from datetime import date
from typing import Any

import psycopg

CAST_VOTES = ("pour", "contre", "abstention")
# Non-voters who preside (president of the Assemblée, of the sitting): not counted as absent.
EXCUSED_CAUSES = ("PAN", "PSE")

# A deputy's latest seat and latest group in the legislature %(legislature)s: the open
# one if any, else the most recent.
_LATEST = """
    seat AS (
        SELECT DISTINCT ON (deputy_id) *
        FROM mandates
        WHERE legislature = %(legislature)s::text
        ORDER BY deputy_id, (date_end IS NULL) DESC, date_start DESC
    ),
    cur AS (
        SELECT DISTINCT ON (deputy_id) deputy_id, group_id
        FROM group_memberships
        WHERE legislature = %(legislature)s::text
        ORDER BY deputy_id, (date_end IS NULL) DESC, date_start DESC
    )
"""


# Whether the group {g} ended before its legislature did (every group of a past
# legislature ends with it).
_DISSOLVED = """
    ({g}.date_end IS NOT NULL AND {g}.date_end < (
        SELECT max(coalesce(o.date_end, 'infinity')) FROM groups o
        WHERE o.legislature = {g}.legislature
    ))
"""


def _group(row: dict, prefix: str = "group_") -> dict | None:
    if row.get(f"{prefix}id") is None:
        return None
    return {
        "id": row[f"{prefix}id"],
        "name": row[f"{prefix}name"],
        "short_name": row[f"{prefix}short_name"],
        "color": row[f"{prefix}color"],
    }


def _split_total(rows: list[dict]) -> tuple[int, list[dict]]:
    total = rows[0].pop("total") if rows else 0
    for row in rows[1:]:
        row.pop("total", None)
    return total, rows


def get_meta(conn: psycopg.Connection) -> dict[str, str]:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}


def legislatures(conn: psycopg.Connection) -> list[str]:
    """The legislatures in the database, oldest first."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'legislatures'").fetchone()
    if row:
        return sorted(row["value"].split(","), key=int)
    rows = conn.execute(
        "SELECT DISTINCT legislature FROM scrutins WHERE legislature IS NOT NULL"
    ).fetchall()
    return sorted((r["legislature"] for r in rows), key=int)


# Deputies


def _deputy_summary(row: dict) -> dict:
    return {
        "id": row["id"],
        "civility": row["civility"],
        "first_name": row["first_name"],
        "last_name": row["last_name"],
        "group": _group(row),
        "department": row["department"],
        "department_code": row["department_code"],
        "constituency": row["constituency"],
        "active": row["active"],
    }


def list_deputies(
    conn: psycopg.Connection,
    legislature: str,
    q: str | None = None,
    group_id: str | None = None,
    active: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    rows = conn.execute(
        f"""
        WITH {_LATEST}
        SELECT d.id, d.civility, d.first_name, d.last_name,
               g.id AS group_id, g.name AS group_name, g.short_name AS group_short_name,
               g.color AS group_color,
               seat.department, seat.department_code, seat.constituency,
               seat.date_end IS NULL AS active,
               count(*) OVER () AS total
        FROM deputies d
        JOIN seat ON seat.deputy_id = d.id
        LEFT JOIN cur ON cur.deputy_id = d.id
        LEFT JOIN groups g ON g.id = cur.group_id
        WHERE (%(q)s::text IS NULL
               OR unaccent(d.first_name || ' ' || d.last_name || ' ' || d.first_name || ' '
                           || coalesce(seat.department, ''))
                  ILIKE '%%' || unaccent(%(q)s::text) || '%%')
          AND (%(group_id)s::text IS NULL OR cur.group_id = %(group_id)s::text)
          AND (%(active)s::boolean IS NULL OR (seat.date_end IS NULL) = %(active)s::boolean)
        ORDER BY unaccent(d.sort_name), unaccent(d.first_name)
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {
            "legislature": legislature,
            "q": q or None,
            "group_id": group_id,
            "active": active,
            "limit": limit,
            "offset": offset,
        },
    ).fetchall()
    total, rows = _split_total(rows)
    return total, [_deputy_summary(r) for r in rows]


def deputy_legislatures(conn: psycopg.Connection, deputy_id: str) -> list[str]:
    """The legislatures in which the deputy held a seat, oldest first."""
    rows = conn.execute(
        """
        SELECT DISTINCT legislature FROM mandates
        WHERE deputy_id = %s AND legislature IS NOT NULL
        """,
        (deputy_id,),
    ).fetchall()
    return sorted((r["legislature"] for r in rows), key=int)


def get_deputy(
    conn: psycopg.Connection, deputy_id: str, legislature: str | None = None
) -> dict | None:
    """A deputy as they were in the legislature: their seat, group and statistics there.

    Without a legislature, or one in which they did not sit, the latest one they sat in.
    """
    sat_in = deputy_legislatures(conn, deputy_id)
    if not sat_in:
        return None
    if legislature not in sat_in:
        legislature = sat_in[-1]
    row = conn.execute(
        f"""
        WITH {_LATEST}
        SELECT d.*, g.id AS group_id, g.name AS group_name, g.short_name AS group_short_name,
               g.color AS group_color,
               seat.department, seat.department_code, seat.constituency,
               seat.date_end IS NULL AS active
        FROM deputies d
        JOIN seat ON seat.deputy_id = d.id
        LEFT JOIN cur ON cur.deputy_id = d.id
        LEFT JOIN groups g ON g.id = cur.group_id
        WHERE d.id = %(id)s
        """,
        {"id": deputy_id, "legislature": legislature},
    ).fetchone()
    if row is None:
        return None
    deputy = _deputy_summary(row)
    deputy["birth_date"] = row["birth_date"]
    deputy["profession"] = row["profession"]
    deputy["legislature"] = legislature
    deputy["legislatures"] = sat_in

    deputy["mandates"] = conn.execute(
        """
        SELECT id, date_start, date_end, department, department_code, constituency,
               cause_start, cause_end, hemicycle_seat, legislature
        FROM mandates WHERE deputy_id = %s ORDER BY date_start
        """,
        (deputy_id,),
    ).fetchall()

    memberships = conn.execute(
        """
        SELECT m.role, m.date_start, m.date_end,
               g.id AS group_id, g.name AS group_name, g.short_name AS group_short_name,
               g.color AS group_color
        FROM group_memberships m JOIN groups g ON g.id = m.group_id
        WHERE m.deputy_id = %s ORDER BY m.date_start
        """,
        (deputy_id,),
    ).fetchall()
    deputy["groups"] = [
        {
            "group": _group(m),
            "role": m["role"],
            "date_start": m["date_start"],
            "date_end": m["date_end"],
        }
        for m in memberships
    ]

    deputy["stats"] = deputy_stats(conn, deputy_id, legislature)
    return deputy


def deputy_stats(conn: psycopg.Connection, deputy_id: str, legislature: str) -> dict:
    """The deputy's votes and participation in the scrutins of the legislature."""
    params = {
        "id": deputy_id,
        "legislature": legislature,
        "cast": list(CAST_VOTES),
        "excused": list(EXCUSED_CAUSES),
    }
    counts = conn.execute(
        """
        SELECT count(*) FILTER (WHERE position = 'pour') AS pour,
               count(*) FILTER (WHERE position = 'contre') AS contre,
               count(*) FILTER (WHERE position = 'abstention') AS abstention,
               count(*) FILTER (WHERE position = 'non_votant') AS non_votant,
               count(*) FILTER (WHERE position = 'non_votant' AND cause = ANY(%(excused)s))
                   AS excused
        FROM votes v JOIN scrutins s ON s.id = v.scrutin_id
        WHERE v.deputy_id = %(id)s AND s.legislature = %(legislature)s
        """,
        params,
    ).fetchone()
    excused = counts.pop("excused")

    # Public votes held while the deputy held a seat.
    during = conn.execute(
        """
        SELECT count(DISTINCT s.id) AS n
        FROM scrutins s JOIN mandates m ON m.deputy_id = %(id)s
         AND m.legislature = s.legislature
         AND s.date >= m.date_start AND (m.date_end IS NULL OR s.date <= m.date_end)
        WHERE s.legislature = %(legislature)s
        """,
        params,
    ).fetchone()["n"]

    # How often the deputy voted like most of their group, on the same vote.
    agreement = conn.execute(
        """
        WITH mine AS (
            SELECT v.scrutin_id, v.group_id, v.position
            FROM votes v JOIN scrutins s ON s.id = v.scrutin_id
            WHERE v.deputy_id = %(id)s AND v.position = ANY(%(cast)s)
              AND s.legislature = %(legislature)s
        ),
        majority AS (
            SELECT v.scrutin_id, mode() WITHIN GROUP (ORDER BY v.position) AS position
            FROM votes v JOIN mine USING (scrutin_id, group_id)
            WHERE v.position = ANY(%(cast)s) AND v.deputy_id <> %(id)s
            GROUP BY v.scrutin_id
        )
        SELECT count(*) FILTER (WHERE mine.position = majority.position) AS same,
               count(*) AS compared
        FROM mine JOIN majority USING (scrutin_id)
        """,
        params,
    ).fetchone()

    cast = counts["pour"] + counts["contre"] + counts["abstention"]
    expected = during - excused
    return {
        **counts,
        "scrutins_during_mandate": during,
        "excused": excused,
        "participation_rate": round(cast / expected, 4) if expected > 0 else None,
        "group_agreement_rate": (
            round(agreement["same"] / agreement["compared"], 4) if agreement["compared"] else None
        ),
    }


def deputy_votes(
    conn: psycopg.Connection,
    deputy_id: str,
    position: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    legislature: str | None = None,
) -> tuple[int, list[dict]]:
    rows = conn.execute(
        """
        SELECT s.id, s.number, s.date, s.type_code, s.title, s.result,
               s.dossier_id, s.dossier_title,
               v.position, v.by_delegation, v.cause,
               c.intended_position, c.kind AS correction_kind,
               count(*) OVER () AS total
        FROM votes v
        JOIN scrutins s ON s.id = v.scrutin_id
        LEFT JOIN vote_corrections c ON c.scrutin_id = v.scrutin_id AND c.deputy_id = v.deputy_id
        WHERE v.deputy_id = %(id)s
          AND (%(position)s::text IS NULL OR v.position = %(position)s::text)
          AND (%(q)s::text IS NULL OR s.search @@ websearch_to_tsquery('fr_unaccent', %(q)s::text))
          AND (%(legislature)s::text IS NULL OR s.legislature = %(legislature)s::text)
        ORDER BY s.date DESC, s.number DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {
            "id": deputy_id,
            "position": position,
            "q": q or None,
            "legislature": legislature,
            "limit": limit,
            "offset": offset,
        },
    ).fetchall()
    total, rows = _split_total(rows)
    return total, [
        {
            "scrutin": {
                k: r[k]
                for k in (
                    "id",
                    "number",
                    "date",
                    "type_code",
                    "title",
                    "result",
                    "dossier_id",
                    "dossier_title",
                )
            },
            "position": r["position"],
            "by_delegation": r["by_delegation"],
            "cause": r["cause"],
            "correction": (
                {"intended_position": r["intended_position"], "kind": r["correction_kind"]}
                if r["intended_position"]
                else None
            ),
        }
        for r in rows
    ]


# Groups


def list_groups(conn: psycopg.Connection, legislature: str) -> list[dict]:
    """The groups of the legislature with their number of members and participation.

    members: deputies in office in the group today, or for a dissolved group, on the
    day it was dissolved.
    """
    return conn.execute(
        f"""
        WITH counted AS (
            SELECT g.id, count(DISTINCT m.deputy_id) FILTER (
                       WHERE CASE
                           WHEN g.date_end IS NULL THEN m.date_end IS NULL AND EXISTS (
                               SELECT 1 FROM mandates s WHERE s.deputy_id = m.deputy_id
                               AND s.date_end IS NULL AND s.legislature = g.legislature)
                           ELSE m.date_end >= g.date_end
                       END
                   ) AS members
            FROM groups g LEFT JOIN group_memberships m ON m.group_id = g.id
            WHERE g.legislature = %(legislature)s
            GROUP BY g.id
        ),
        participation AS (
            SELECT group_id,
                   sum(pour + contre + abstention) AS voted, sum(seats - excused) AS expected
            FROM group_scrutin_stats WHERE legislature = %(legislature)s
            GROUP BY group_id
        )
        SELECT g.*, counted.members, {_DISSOLVED.format(g="g")} AS dissolved,
               CASE WHEN p.expected > 0 THEN round(p.voted::numeric / p.expected, 4)::float
               END AS participation_rate
        FROM groups g
        JOIN counted ON counted.id = g.id
        LEFT JOIN participation p ON p.group_id = g.id
        ORDER BY (g.date_end IS NULL) DESC, counted.members DESC, g.name
        """,
        {"legislature": legislature},
    ).fetchall()


def get_group(conn: psycopg.Connection, group_id: str) -> dict | None:
    group = conn.execute(
        f"SELECT g.*, {_DISSOLVED.format(g='g')} AS dissolved FROM groups g WHERE g.id = %s",
        (group_id,),
    ).fetchone()
    if group is None:
        return None
    # A dissolved group, or one of a past legislature, has no member in office.
    _, members = list_deputies(
        conn,
        group["legislature"],
        group_id=group_id,
        active=True if group["date_end"] is None else None,
        limit=1000,
    )
    group["members"] = members
    group["stats"] = group_stats(conn, group_id)
    group["agreement"] = [
        {"group": row["other"], **{k: row[k] for k in ("compared", "same", "rate")}}
        for row in group_agreement(conn, group["legislature"], group_id=group_id)
    ]
    return group


def _rate(part, whole) -> float | None:
    return round(part / whole, 4) if whole else None


def group_stats(conn: psycopg.Connection, group_id: str) -> dict:
    """Participation and votes of the group's members in the scrutins of its legislature.

    participation_rate: votes cast (pour, contre, abstention) by the members over the
    seats the group held at each scrutin. mean_member_participation_rate: the mean of
    each member's own rate while in the group, so every member weighs the same. Members
    presiding the sitting or the Assemblée are not counted as absent.
    """
    totals = conn.execute(
        """
        SELECT count(*) AS scrutins,
               coalesce(sum(seats), 0)::int AS seats,
               coalesce(sum(excused), 0)::int AS excused,
               coalesce(sum(pour), 0)::int AS pour,
               coalesce(sum(contre), 0)::int AS contre,
               coalesce(sum(abstention), 0)::int AS abstention,
               coalesce(sum(non_votant), 0)::int AS non_votant
        FROM group_scrutin_stats WHERE group_id = %s
        """,
        (group_id,),
    ).fetchone()
    members = conn.execute(
        """
        SELECT count(*) AS members,
               avg(voted::numeric / (scrutins - excused))::float AS mean_rate
        FROM group_member_stats WHERE group_id = %s AND scrutins > excused
        """,
        (group_id,),
    ).fetchone()
    voted = totals["pour"] + totals["contre"] + totals["abstention"]
    return {
        **totals,
        "voted": voted,
        "participation_rate": _rate(voted, totals["seats"] - totals["excused"]),
        "mean_member_participation_rate": (
            round(members["mean_rate"], 4) if members["mean_rate"] is not None else None
        ),
        "members_counted": members["members"],
    }


def group_agreement(
    conn: psycopg.Connection, legislature: str, group_id: str | None = None
) -> list[dict]:
    """How often two groups of the legislature took the same majority position.

    Only scrutins where both groups have a majority (no tie) are compared. One row per
    ordered pair (a, b) with a != b; with group_id, only the pairs where a is that group,
    most similar first.
    """
    rows = conn.execute(
        f"""
        SELECT ga.id AS a_id, ga.name AS a_name, ga.short_name AS a_short_name,
               ga.color AS a_color, {_DISSOLVED.format(g="ga")} AS a_dissolved,
               gb.id AS b_id, gb.name AS b_name, gb.short_name AS b_short_name,
               gb.color AS b_color, {_DISSOLVED.format(g="gb")} AS b_dissolved,
               count(*) AS compared,
               count(*) FILTER (WHERE a.majority = b.majority) AS same
        FROM group_scrutin_stats a
        JOIN group_scrutin_stats b ON b.scrutin_id = a.scrutin_id AND b.group_id <> a.group_id
        JOIN groups ga ON ga.id = a.group_id AND ga.legislature = %(legislature)s
        JOIN groups gb ON gb.id = b.group_id AND gb.legislature = %(legislature)s
        WHERE a.legislature = %(legislature)s
          AND a.majority IS NOT NULL AND b.majority IS NOT NULL
          AND (%(group_id)s::text IS NULL OR a.group_id = %(group_id)s::text)
        GROUP BY ga.id, gb.id
        ORDER BY ga.id,
                 count(*) FILTER (WHERE a.majority = b.majority)::float / count(*) DESC,
                 gb.name
        """,
        {"legislature": legislature, "group_id": group_id},
    ).fetchall()
    return [
        {
            "group": {**_group(r, "a_"), "dissolved": r["a_dissolved"]},
            "other": {**_group(r, "b_"), "dissolved": r["b_dissolved"]},
            "compared": r["compared"],
            "same": r["same"],
            "rate": _rate(r["same"], r["compared"]),
        }
        for r in rows
    ]


def groups_left_to_right(conn: psycopg.Connection, legislature: str) -> list[dict]:
    """The groups of the legislature that took part in its scrutins, from left to right.

    Seat numbers in the hemicycle run from the right (1) to the left, as in
    static/hemicycle.js; groups without known seats come last.
    """
    return conn.execute(
        f"""
        WITH seats AS (
            SELECT gm.group_id,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY m.hemicycle_seat) AS median
            FROM group_member_stats gm
            JOIN mandates m ON m.deputy_id = gm.deputy_id AND m.legislature = gm.legislature
            WHERE gm.legislature = %(legislature)s AND m.hemicycle_seat IS NOT NULL
            GROUP BY gm.group_id
        )
        SELECT g.id, g.name, g.short_name, g.color, g.date_start, g.date_end,
               {_DISSOLVED.format(g="g")} AS dissolved
        FROM groups g LEFT JOIN seats ON seats.group_id = g.id
        WHERE g.legislature = %(legislature)s
          AND EXISTS (SELECT 1 FROM group_scrutin_stats s WHERE s.group_id = g.id)
        ORDER BY seats.median DESC NULLS LAST, g.name
        """,
        {"legislature": legislature},
    ).fetchall()


def group_votes(
    conn: psycopg.Connection, group_id: str, limit: int = 50, offset: int = 0
) -> tuple[int, list[dict]]:
    rows = conn.execute(
        """
        SELECT s.id, s.number, s.date, s.type_code, s.title, s.result,
               count(*) FILTER (WHERE v.position = 'pour') AS pour,
               count(*) FILTER (WHERE v.position = 'contre') AS contre,
               count(*) FILTER (WHERE v.position = 'abstention') AS abstention,
               count(*) FILTER (WHERE v.position = 'non_votant') AS non_votant,
               count(*) OVER () AS total
        FROM votes v JOIN scrutins s ON s.id = v.scrutin_id
        WHERE v.group_id = %s
        GROUP BY s.id
        ORDER BY s.date DESC, s.number DESC
        LIMIT %s OFFSET %s
        """,
        (group_id, limit, offset),
    ).fetchall()
    total, rows = _split_total(rows)
    return total, [
        {
            "scrutin": {k: r[k] for k in ("id", "number", "date", "type_code", "title", "result")},
            "counts": _counts(r),
            "majority": majority(r),
        }
        for r in rows
    ]


def _counts(row: dict) -> dict:
    return {k: row[k] for k in ("pour", "contre", "abstention", "non_votant")}


def majority(counts: dict) -> str | None:
    """The most common position among pour, contre, abstention; None on a tie or no votes."""
    ranked = sorted(((counts[p], p) for p in CAST_VOTES), reverse=True)
    if ranked[0][0] == 0 or ranked[0][0] == ranked[1][0]:
        return None
    return ranked[0][1]


# Scrutins


SCRUTIN_SUMMARY = (
    "id",
    "legislature",
    "number",
    "date",
    "type_code",
    "type_label",
    "result",
    "title",
    "dossier_id",
    "dossier_title",
    "pour",
    "contre",
    "abstentions",
)


def _scrutin_filters(
    legislature: str | None = None,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    type_code: str | None = None,
    result: str | None = None,
    dossier_id: str | None = None,
) -> tuple[str, dict]:
    """The WHERE conditions shared by the scrutin list and its previous/next links."""
    sql = """
        (%(q)s::text IS NULL OR search @@ websearch_to_tsquery('fr_unaccent', %(q)s::text))
        AND (%(date_from)s::date IS NULL OR date >= %(date_from)s::date)
        AND (%(date_to)s::date IS NULL OR date <= %(date_to)s::date)
        AND (%(type_code)s::text IS NULL OR type_code = %(type_code)s::text)
        AND (%(result)s::text IS NULL OR result = %(result)s::text)
        AND (%(dossier_id)s::text IS NULL OR dossier_id = %(dossier_id)s::text)
        AND (%(legislature)s::text IS NULL OR legislature = %(legislature)s::text)
    """
    params = {
        "legislature": legislature,
        "q": q or None,
        "date_from": date_from,
        "date_to": date_to,
        "type_code": type_code or None,
        "result": result or None,
        "dossier_id": dossier_id or None,
    }
    return sql, params


def list_scrutins(
    conn: psycopg.Connection,
    legislature: str | None = None,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    type_code: str | None = None,
    result: str | None = None,
    dossier_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    where, params = _scrutin_filters(
        legislature, q, date_from, date_to, type_code, result, dossier_id
    )
    rows = conn.execute(
        f"""
        SELECT {", ".join(SCRUTIN_SUMMARY)}, count(*) OVER () AS total
        FROM scrutins
        WHERE {where}
        ORDER BY date DESC, number DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {**params, "limit": limit, "offset": offset},
    ).fetchall()
    return _split_total(rows)


def latest_scrutin_id(conn: psycopg.Connection, legislature: str | None = None) -> str | None:
    row = conn.execute(
        """
        SELECT id FROM scrutins
        WHERE %(legislature)s::text IS NULL OR legislature = %(legislature)s::text
        ORDER BY date DESC, number DESC LIMIT 1
        """,
        {"legislature": legislature},
    ).fetchone()
    return row["id"] if row else None


def scrutin_neighbors(conn: psycopg.Connection, scrutin_id: str, **filters) -> dict:
    """The closest older ("prev") and newer ("next") scrutins that match the filters."""
    where, params = _scrutin_filters(**filters)
    params["id"] = scrutin_id

    def closest(op: str, order: str) -> str | None:
        row = conn.execute(
            f"""
            SELECT id FROM scrutins
            WHERE {where}
              AND (date, number) {op} (SELECT date, number FROM scrutins WHERE id = %(id)s)
            ORDER BY date {order}, number {order}
            LIMIT 1
            """,
            params,
        ).fetchone()
        return row["id"] if row else None

    return {"prev": closest("<", "DESC"), "next": closest(">", "ASC")}


def get_scrutin(conn: psycopg.Connection, scrutin_id: str) -> dict | None:
    scrutin = conn.execute("SELECT * FROM scrutins WHERE id = %s", (scrutin_id,)).fetchone()
    if scrutin is None:
        return None
    scrutin.pop("search", None)

    votes = conn.execute(
        """
        SELECT d.id, d.civility, d.first_name, d.last_name,
               g.id AS group_id, g.name AS group_name, g.short_name AS group_short_name,
               g.color AS group_color,
               v.position, v.by_delegation, v.cause,
               c.intended_position, c.kind AS correction_kind
        FROM votes v
        JOIN deputies d ON d.id = v.deputy_id
        JOIN groups g ON g.id = v.group_id
        LEFT JOIN vote_corrections c ON c.scrutin_id = v.scrutin_id AND c.deputy_id = v.deputy_id
        WHERE v.scrutin_id = %s
        ORDER BY unaccent(d.sort_name), unaccent(d.first_name)
        """,
        (scrutin_id,),
    ).fetchall()

    by_group: dict[str, dict[str, Any]] = {}
    for v in votes:
        entry = by_group.setdefault(
            v["group_id"],
            {
                "group": _group(v),
                "counts": {"pour": 0, "contre": 0, "abstention": 0, "non_votant": 0},
            },
        )
        entry["counts"][v["position"]] += 1
    for entry in by_group.values():
        entry["majority"] = majority(entry["counts"])

    scrutin["groups"] = sorted(by_group.values(), key=lambda e: -sum(e["counts"].values()))
    scrutin["votes"] = [
        {
            "deputy": {
                "id": v["id"],
                "civility": v["civility"],
                "first_name": v["first_name"],
                "last_name": v["last_name"],
            },
            "group": _group(v),
            "position": v["position"],
            "by_delegation": v["by_delegation"],
            "cause": v["cause"],
            "correction": (
                {"intended_position": v["intended_position"], "kind": v["correction_kind"]}
                if v["intended_position"]
                else None
            ),
        }
        for v in votes
    ]
    return scrutin


def seat_key(department_code: str, constituency: int) -> str:
    """The id of a circonscription on the map, e.g. "75-03", "2A-01", "099-05"."""
    return f"{department_code}-{constituency:02d}"


def scrutin_seats(conn: psycopg.Connection, scrutin_id: str) -> list[dict] | None:
    """Every circonscription that had a deputy on the day of the vote, and how they voted.

    position is "absent" when the deputy held the seat but did not take part. Vacant
    seats are left out.
    """
    if conn.execute("SELECT 1 FROM scrutins WHERE id = %s", (scrutin_id,)).fetchone() is None:
        return None
    rows = conn.execute(
        """
        WITH s AS (SELECT id, date, legislature FROM scrutins WHERE id = %s),
        -- On the day a seat changes hands, both mandates can cover the date: keep the
        -- deputy who voted, else the newer one.
        seat AS (
            SELECT DISTINCT ON (m.department_code, m.constituency)
                   m.department, m.department_code, m.constituency, m.deputy_id,
                   m.hemicycle_seat
            FROM mandates m
            CROSS JOIN s
            LEFT JOIN votes v ON v.scrutin_id = s.id AND v.deputy_id = m.deputy_id
            WHERE m.date_start <= s.date AND (m.date_end IS NULL OR m.date_end >= s.date)
              AND m.legislature = s.legislature
              AND m.department_code IS NOT NULL AND m.constituency IS NOT NULL
            ORDER BY m.department_code, m.constituency,
                     (v.deputy_id IS NOT NULL) DESC, m.date_start DESC
        )
        SELECT seat.department, seat.department_code, seat.constituency, seat.hemicycle_seat,
               d.id, d.civility, d.first_name, d.last_name,
               g.id AS group_id, g.name AS group_name, g.short_name AS group_short_name,
               g.color AS group_color,
               v.position, v.by_delegation, v.cause,
               c.intended_position, c.kind AS correction_kind
        FROM seat
        CROSS JOIN s
        JOIN deputies d ON d.id = seat.deputy_id
        LEFT JOIN votes v ON v.scrutin_id = s.id AND v.deputy_id = seat.deputy_id
        LEFT JOIN LATERAL (
            SELECT gm.group_id FROM group_memberships gm
            WHERE gm.deputy_id = seat.deputy_id
              AND gm.date_start <= s.date AND (gm.date_end IS NULL OR gm.date_end >= s.date)
            ORDER BY gm.date_start DESC
            LIMIT 1
        ) gm ON true
        LEFT JOIN groups g ON g.id = coalesce(v.group_id, gm.group_id)
        LEFT JOIN vote_corrections c ON c.scrutin_id = s.id AND c.deputy_id = seat.deputy_id
        ORDER BY seat.department_code, seat.constituency
        """,
        (scrutin_id,),
    ).fetchall()
    return [
        {
            "key": seat_key(r["department_code"], r["constituency"]),
            "department": r["department"],
            "department_code": r["department_code"],
            "constituency": r["constituency"],
            "hemicycle_seat": r["hemicycle_seat"],
            "deputy": {
                "id": r["id"],
                "civility": r["civility"],
                "first_name": r["first_name"],
                "last_name": r["last_name"],
            },
            "group": _group(r),
            "position": r["position"] or "absent",
            "by_delegation": bool(r["by_delegation"]),
            "cause": r["cause"],
            "correction": (
                {"intended_position": r["intended_position"], "kind": r["correction_kind"]}
                if r["intended_position"]
                else None
            ),
        }
        for r in rows
    ]
