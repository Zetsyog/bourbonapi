# SPDX-License-Identifier: AGPL-3.0-or-later
"""The website as static files, for a host without Python or Postgres (GitHub Pages).

Only one legislature is published, and there is no API. The pages are rendered by the
web app itself in static mode (see StaticMode): their links carry the base URL, and the
long lists (votes, search results, pagination) are left out. static/static_site.js
builds those in the browser from compact JSON files, written here under data/:

    people.json             deputies, groups, departments and dossiers, referenced by index
    scrutins.json           every scrutin of the legislature, newest first
    scrutins/<id>.json      the seats of a scrutin, and the votes of deputies without a seat
    deputes/<id>.json       a deputy's votes
    groupes/<id>.json       a group's position in each scrutin

Rows are arrays, not objects, and refer to deputies, groups and scrutins by their index
in people.json and scrutins.json, which keeps the site well under 1 GB.
"""

import json
import logging
import shutil
import time
import warnings
from collections.abc import Iterable
from importlib.resources import as_file, files
from pathlib import Path

import psycopg

from . import queries
from .config import Settings, StaticMode

log = logging.getLogger(__name__)

# The short codes of the positions in the data files. Keep in sync with static_site.js.
POSITIONS = {
    "pour": "p",
    "contre": "c",
    "abstention": "a",
    "non_votant": "n",
    "non_votant_volontaire": "v",
    "absent": "x",
}
ALL = 1_000_000  # a limit larger than any list
MARKER = ".nojekyll"  # also marks a folder as a previous build, safe to replace
SIZE_WARNING = 900 * 1024 * 1024  # GitHub Pages publishes sites of at most 1 GB


class BuildError(Exception):
    pass


def normalize_base_url(base_url: str) -> str:
    """Make the base URL start and end with a slash: "bourbonapi" -> "/bourbonapi/".

    A full URL (https://...) is kept, with a trailing slash.
    """
    base_url = base_url.strip()
    if "://" not in base_url and not base_url.startswith("/"):
        base_url = "/" + base_url
    return base_url if base_url.endswith("/") else base_url + "/"


def _dump(path: Path, data) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    path.write_text(text, encoding="utf-8")
    return len(text.encode())


def _trim(row: list) -> list:
    """Drop the trailing empty fields of a row: they are optional in the data files."""
    while row and row[-1] in (None, 0, False):
        row.pop()
    return row


def _correction(c: dict | None) -> list | None:
    return [c["intended_position"], c["kind"]] if c else None


class _Index:
    """Deputies and groups by id, and their index in people.json."""

    def __init__(self, conn: psycopg.Connection, legislature: str):
        self.conn = conn
        groups = conn.execute(
            "SELECT id, name, short_name, color FROM groups ORDER BY legislature, id"
        ).fetchall()
        self.published = {g["id"] for g in queries.list_groups(conn, legislature)}
        self.groups = [
            [g["id"], g["name"], g["short_name"], g["color"], int(g["id"] in self.published)]
            for g in groups
        ]
        self.group_index = {g[0]: i for i, g in enumerate(self.groups)}
        self.departments: dict[str, str] = {}

        _, deputies = queries.list_deputies(conn, legislature, active=None, limit=ALL)
        self.deputies: list[list] = []
        self.deputy_index: dict[str, int] = {}
        for d in deputies:
            self._add_deputy(d)

    def _add_deputy(self, d: dict) -> int:
        if d.get("department_code") and d.get("department"):
            self.departments[d["department_code"]] = d["department"]
        self.deputy_index[d["id"]] = len(self.deputies)
        self.deputies.append(
            [
                d["id"],
                d["first_name"],
                d["last_name"],
                d["civility"],
                self.group(d.get("group")),
                d.get("department"),
                d.get("constituency"),
                int(bool(d.get("active"))),
            ]
        )
        return self.deputy_index[d["id"]]

    def deputy(self, d: dict) -> int:
        """The index of a deputy ({id, first_name, ...}), added if not listed yet."""
        if d["id"] in self.deputy_index:
            return self.deputy_index[d["id"]]
        # Should not happen: every deputy who voted held a seat in the legislature.
        log.warning("Deputy %s is not in the list of the legislature", d["id"])
        return self._add_deputy(d)

    def group(self, g: dict | None) -> int | None:
        if g is None:
            return None
        if g["id"] not in self.group_index:
            self.group_index[g["id"]] = len(self.groups)
            self.groups.append([g["id"], g["name"], g["short_name"], g["color"], 0])
        return self.group_index[g["id"]]


def _scrutin_data(conn, index: _Index, scrutin_id: str) -> dict:
    seats = queries.scrutin_seats(conn, scrutin_id) or []
    rows = []
    seated = set()
    for s in seats:
        index.departments.setdefault(s["department_code"], s["department"])
        seated.add(s["deputy"]["id"])
        rows.append(
            _trim(
                [
                    s["key"],
                    s["hemicycle_seat"],
                    index.deputy(s["deputy"]),
                    index.group(s["group"]),
                    POSITIONS[s["position"]],
                    int(s["by_delegation"]),
                    s["cause"],
                    _correction(s["correction"]),
                ]
            )
        )
    data = {"seats": rows}
    # The vote list is made from the seats; add whoever voted without holding a seat.
    extra = [
        _trim(
            [
                index.deputy(v["deputy"]),
                index.group(v["group"]),
                POSITIONS[v["position"]],
                int(bool(v["by_delegation"])),
                v["cause"],
                _correction(v["correction"]),
            ]
        )
        for v in queries.get_scrutin(conn, scrutin_id)["votes"]
        if v["deputy"]["id"] not in seated
    ]
    if extra:
        data["extra"] = extra
    return data


def _prepare(out: Path) -> None:
    """Empty the output folder: refuse unless it is new, empty or a previous build."""
    if out.exists():
        if not out.is_dir():
            raise BuildError(f"{out} is not a folder")
        if any(out.iterdir()) and not (out / MARKER).exists():
            raise BuildError(
                f"{out} is not empty and is not a previous build (no {MARKER}): "
                "choose another folder"
            )
        shutil.rmtree(out)
    out.mkdir(parents=True)


def _write_page(out: Path, path: str, html: bytes) -> int:
    """Write a page at its link: "/scrutins/X" -> scrutins/X/index.html."""
    rel = path.strip("/")
    target = out / rel if rel.endswith(".html") else out / rel / "index.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(html)
    return len(html)


def _render_pages(settings: Settings, out: Path, paths: Iterable[str]) -> tuple[int, int]:
    """Render each path with the web app in static mode. Returns (pages, bytes)."""
    with warnings.catch_warnings():
        # Starlette's test client warns about httpx, which is fine for this use.
        warnings.simplefilter("ignore", DeprecationWarning)
        from fastapi.testclient import TestClient

    from .app import create_app

    count = size = 0
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per page otherwise
    with TestClient(create_app(settings), raise_server_exceptions=True) as client:
        for path in paths:
            r = client.get(path, follow_redirects=False)
            if r.status_code != 200:
                raise BuildError(f"{path}: HTTP {r.status_code}")
            size += _write_page(out, path.partition("?")[0], r.content)
            count += 1
            if count % 1000 == 0:
                log.info("%d pages", count)
    return count, size


def build(
    settings: Settings,
    conn: psycopg.Connection,
    out: Path,
    base_url: str = "/",
    legislature: str | None = None,
) -> dict:
    """Write the static site to out. Returns counts and sizes."""
    started = time.monotonic()
    base_url = normalize_base_url(base_url)
    available = queries.legislatures(conn)
    if not available:
        raise BuildError("The database is empty: run bourbonapi ingest first")
    legislature = legislature or available[-1]
    if legislature not in available:
        raise BuildError(f"Legislature {legislature} is not in the database ({available})")

    _prepare(out)
    (out / MARKER).write_text("")
    data = out / "data"
    size = 0

    index = _Index(conn, legislature)
    _, scrutins = queries.list_scrutins(conn, legislature, limit=ALL)
    scrutin_index = {s["id"]: i for i, s in enumerate(scrutins)}
    dossiers = {s["dossier_id"]: s["dossier_title"] for s in scrutins if s["dossier_id"]}
    size += _dump(
        data / "scrutins.json",
        {
            "legislature": legislature,
            "scrutins": [
                [
                    s["id"],
                    s["number"],
                    s["date"].isoformat(),
                    s["type_code"],
                    s["result"],
                    s["title"],
                    s["pour"],
                    s["contre"],
                    s["abstentions"],
                    s["dossier_id"],
                ]
                for s in scrutins
            ],
        },
    )
    log.info("Legislature %s: %d scrutins", legislature, len(scrutins))

    for i, s in enumerate(scrutins, 1):
        size += _dump(data / "scrutins" / f"{s['id']}.json", _scrutin_data(conn, index, s["id"]))
        if i % 1000 == 0:
            log.info("%d scrutin data files", i)

    deputy_ids = [d[0] for d in index.deputies]
    for deputy_id in deputy_ids:
        _, votes = queries.deputy_votes(conn, deputy_id, limit=ALL, legislature=legislature)
        rows = [
            _trim(
                [
                    scrutin_index[v["scrutin"]["id"]],
                    POSITIONS[v["position"]],
                    int(bool(v["by_delegation"])),
                    v["cause"],
                    _correction(v["correction"]),
                ]
            )
            for v in votes
        ]
        size += _dump(data / "deputes" / f"{deputy_id}.json", {"votes": rows})

    for group_id in sorted(index.published):
        _, votes = queries.group_votes(conn, group_id, limit=ALL)
        rows = [
            [
                scrutin_index[v["scrutin"]["id"]],
                POSITIONS.get(v["majority"]),
                v["counts"]["pour"],
                v["counts"]["contre"],
                v["counts"]["abstention"],
                v["counts"]["non_votant"],
            ]
            for v in votes
            if v["scrutin"]["id"] in scrutin_index
        ]
        size += _dump(data / "groupes" / f"{group_id}.json", {"votes": rows})

    # Last, once every deputy and group met in the seats is in the index.
    size += _dump(
        data / "people.json",
        {
            "deputies": index.deputies,
            "groups": index.groups,
            "departments": index.departments,
            "dossiers": dossiers,
        },
    )
    log.info("Data files written (%.0f MB)", size / 1e6)

    with as_file(files("bourbonapi").joinpath("static")) as static_dir:
        shutil.copytree(static_dir, out / "static", ignore=shutil.ignore_patterns("__pycache__"))
    size += sum(f.stat().st_size for f in (out / "static").rglob("*") if f.is_file())

    static_settings = Settings(
        database_url=settings.database_url,
        legislatures=settings.legislatures,
        source_code_url=settings.source_code_url,
        cache_dir=settings.cache_dir,
        static=StaticMode(
            base_url=base_url, legislature=legislature, groups=frozenset(index.published)
        ),
    )
    paths = [
        "/",
        "/scrutins",
        "/carte",
        "/deputes",
        "/groupes",
        "/groupes/proximite",
        "/a-propos",
        "/404.html",
        *(f"/groupes/{g}" for g in sorted(index.published)),
        *(f"/deputes/{d}?legislature={legislature}" for d in deputy_ids),
        *(f"/scrutins/{s['id']}" for s in scrutins),
    ]
    pages, html_size = _render_pages(static_settings, out, paths)
    size += html_size

    summary = {
        "legislature": legislature,
        "base_url": base_url,
        "pages": pages,
        "scrutins": len(scrutins),
        "deputies": len(deputy_ids),
        "groups": len(index.published),
        "bytes": size,
        "seconds": round(time.monotonic() - started),
    }
    if size > SIZE_WARNING:
        log.warning("The site is %.0f MB: GitHub Pages publishes at most 1 GB", size / 1e6)
    return summary
