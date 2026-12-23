# SPDX-License-Identifier: AGPL-3.0-or-later
"""SQL queries shared by the API and the web pages. Every function returns plain dicts."""

from datetime import date
from typing import Any

import psycopg

CAST_VOTES = ("pour", "contre", "abstention")

# A deputy's latest seat and latest group: the open one if any, else the most recent.
_LATEST = """
    seat AS (
        SELECT DISTINCT ON (deputy_id) *
        FROM mandates
        ORDER BY deputy_id, (date_end IS NULL) DESC, date_start DESC
    ),
    cur AS (
        SELECT DISTINCT ON (deputy_id) deputy_id, group_id
        FROM group_memberships
        ORDER BY deputy_id, (date_end IS NULL) DESC, date_start DESC
    )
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
        {"q": q or None, "group_id": group_id, "active": active, "limit": limit, "offset": offset},
    ).fetchall()
    total, rows = _split_total(rows)
    return total, [_deputy_summary(r) for r in rows]


def get_deputy(conn: psycopg.Connection, deputy_id: str) -> dict | None:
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
        WHERE d.id = %s
        """,
        (deputy_id,),
    ).fetchone()
    if row is None:
        return None
    deputy = _deputy_summary(row)
    deputy["birth_date"] = row["birth_date"]
    deputy["profession"] = row["profession"]

    deputy["mandates"] = conn.execute(
        """
        SELECT id, date_start, date_end, department, department_code, constituency,
               cause_start, cause_end, hemicycle_seat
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

    deputy["stats"] = deputy_stats(conn, deputy_id)
    return deputy


def deputy_stats(conn: psycopg.Connection, deputy_id: str) -> dict:
    counts = conn.execute(
        """
        SELECT count(*) FILTER (WHERE position = 'pour') AS pour,
               count(*) FILTER (WHERE position = 'contre') AS contre,
               count(*) FILTER (WHERE position = 'abstention') AS abstention,
               count(*) FILTER (WHERE position = 'non_votant') AS non_votant
        FROM votes WHERE deputy_id = %s
        """,
        (deputy_id,),
    ).fetchone()

    # Public votes held while the deputy held a seat.
    during = conn.execute(
        """
        SELECT count(DISTINCT s.id) AS n
        FROM scrutins s JOIN mandates m ON m.deputy_id = %s
         AND s.date >= m.date_start AND (m.date_end IS NULL OR s.date <= m.date_end)
        """,
        (deputy_id,),
    ).fetchone()["n"]

    # How often the deputy voted like most of their group, on the same vote.
    agreement = conn.execute(
        """
        WITH mine AS (
            SELECT scrutin_id, group_id, position FROM votes
            WHERE deputy_id = %(id)s AND position = ANY(%(cast)s)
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
        {"id": deputy_id, "cast": list(CAST_VOTES)},
    ).fetchone()

    cast = counts["pour"] + counts["contre"] + counts["abstention"]
    return {
        **counts,
        "scrutins_during_mandate": during,
        "participation_rate": round(cast / during, 4) if during else None,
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
        ORDER BY s.date DESC, s.number DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {"id": deputy_id, "position": position, "q": q or None, "limit": limit, "offset": offset},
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


def list_groups(conn: psycopg.Connection) -> list[dict]:
    return conn.execute(
        """
        SELECT g.*, count(m.deputy_id) FILTER (
                   WHERE m.date_end IS NULL AND EXISTS (
                       SELECT 1 FROM mandates s WHERE s.deputy_id = m.deputy_id
                       AND s.date_end IS NULL)
               ) AS members
        FROM groups g LEFT JOIN group_memberships m ON m.group_id = g.id
        GROUP BY g.id
        ORDER BY (g.date_end IS NULL) DESC, members DESC, g.name
        """
    ).fetchall()


def get_group(conn: psycopg.Connection, group_id: str) -> dict | None:
    group = conn.execute("SELECT * FROM groups WHERE id = %s", (group_id,)).fetchone()
    if group is None:
        return None
    _, members = list_deputies(conn, group_id=group_id, active=True, limit=1000)
    group["members"] = members
    return group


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
    """
    params = {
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
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    type_code: str | None = None,
    result: str | None = None,
    dossier_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    where, params = _scrutin_filters(q, date_from, date_to, type_code, result, dossier_id)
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


def latest_scrutin_id(conn: psycopg.Connection) -> str | None:
    row = conn.execute("SELECT id FROM scrutins ORDER BY date DESC, number DESC LIMIT 1").fetchone()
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
        WITH s AS (SELECT id, date FROM scrutins WHERE id = %s),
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
