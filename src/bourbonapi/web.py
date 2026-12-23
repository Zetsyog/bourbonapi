# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server-rendered web pages."""

from datetime import date, datetime
from importlib.resources import files
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import queries
from .api import Conn
from .config import DATA_LICENSE, SOURCE

PAGE_SIZE = 50

templates = Jinja2Templates(directory=str(files("bourbonapi").joinpath("templates")))

POSITION_LABELS = {
    "pour": "Pour",
    "contre": "Contre",
    "abstention": "Abstention",
    "non_votant": "Non-votant",
    "non_votant_volontaire": "Non-votant volontaire",
}
CAUSE_LABELS = {
    "PAN": "président de l'Assemblée",
    "PSE": "président de séance",
    "MG": "membre du Gouvernement",
}
# Order and labels of the map legend.
MAP_LEGEND = {
    "pour": "Pour",
    "contre": "Contre",
    "abstention": "Abstention",
    "non_votant": "Non-votant",
    "absent": "Absent",
    "vacant": "Siège vacant",
}
SEATS = 577
TYPE_LABELS = {"SPO": "Scrutin ordinaire", "SPS": "Scrutin solennel", "MOC": "Motion de censure"}
MONTHS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]


def format_date(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        value = value.date()
    return f"{value.day} {MONTHS[value.month - 1]} {value.year}"


def percent(value) -> str:
    return "—" if value is None else f"{value * 100:.0f} %"


templates.env.filters["date_fr"] = format_date
templates.env.filters["position"] = lambda p: POSITION_LABELS.get(p, p or "")
templates.env.filters["cause"] = lambda c: CAUSE_LABELS.get(c, c or "")
templates.env.filters["vote_type"] = lambda t: TYPE_LABELS.get(t, t)
templates.env.filters["percent"] = percent
templates.env.globals["DATA_LICENSE"] = DATA_LICENSE
templates.env.globals["SOURCE"] = SOURCE
templates.env.globals["MAP_LEGEND"] = MAP_LEGEND


def render(request: Request, conn, name: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        name,
        {
            "meta": queries.get_meta(conn),
            "source_code_url": request.app.state.settings.source_code_url,
            **context,
        },
    )


def pages(request: Request, total: int, page: int) -> dict:
    """Pagination links that keep the other query parameters."""
    last = max(1, -(-total // PAGE_SIZE))
    params = {k: v for k, v in request.query_params.items() if k != "page" and v}

    def url(n: int) -> str:
        return "?" + urlencode({**params, "page": n})

    return {
        "page": page,
        "last": last,
        "total": total,
        "prev": url(page - 1) if page > 1 else None,
        "next": url(page + 1) if page < last else None,
    }


Page = Annotated[int, Query(ge=1)]

router = APIRouter(default_response_class=HTMLResponse, include_in_schema=False)


@router.get("/")
def index(request: Request, conn: Conn):
    _, latest = queries.list_scrutins(conn, limit=10)
    _, solemn = queries.list_scrutins(conn, type_code="SPS", limit=5)
    return render(request, conn, "index.html", latest=latest, solemn=solemn)


@router.get("/scrutins")
def scrutins(
    request: Request,
    conn: Conn,
    q: str | None = None,
    type: str | None = None,
    result: str | None = None,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    dossier: str | None = None,
    page: Page = 1,
):
    total, rows = queries.list_scrutins(
        conn,
        q=q,
        type_code=type or None,
        result=result or None,
        date_from=date_from,
        date_to=date_to,
        dossier_id=dossier or None,
        limit=PAGE_SIZE,
        offset=(page - 1) * PAGE_SIZE,
    )
    dossier_title = rows[0]["dossier_title"] if dossier and rows else None
    return render(
        request,
        conn,
        "scrutins.html",
        scrutins=rows,
        pages=pages(request, total, page),
        q=q or "",
        type=type or "",
        result=result or "",
        date_from=date_from,
        date_to=date_to,
        dossier=dossier or "",
        dossier_title=dossier_title,
    )


@router.get("/scrutins/{scrutin_id}")
def scrutin(request: Request, conn: Conn, scrutin_id: str):
    data = queries.get_scrutin(conn, scrutin_id)
    if data is None:
        raise HTTPException(404)
    by_position: dict[str, list] = {p: [] for p in POSITION_LABELS}
    for vote in data["votes"]:
        by_position[vote["position"]].append(vote)
    return render(
        request, conn, "scrutin.html", s=data, by_position=by_position, **map_context(conn, data)
    )


@router.get("/scrutins/{scrutin_id}/carte")
def scrutin_map(scrutin_id: str):
    return RedirectResponse("/carte?" + urlencode({"scrutin": scrutin_id}), status_code=301)


SCRUTIN_TYPES = ("SPO", "SPS", "MOC")
RESULTS = ("adopté", "rejeté")


def map_filters(q: str | None, type: str | None, result: str | None) -> dict:
    """The list filters of the map page, with unknown values dropped."""
    return {
        "q": (q or "").strip() or None,
        "type_code": type if type in SCRUTIN_TYPES else None,
        "result": result if result in RESULTS else None,
    }


def map_scrutin(conn, scrutin_id: str | None, filters: dict) -> dict:
    """The scrutin shown on the map page, its seats and its previous/next links."""
    scrutin_id = scrutin_id or queries.latest_scrutin_id(conn)
    s = conn.execute(
        """
        SELECT id, number, date, type_code, result, title, pour, contre, abstentions, votants
        FROM scrutins WHERE id = %s
        """,
        (scrutin_id,),
    ).fetchone()
    if s is None:
        raise HTTPException(404)
    s["date_fr"] = format_date(s["date"])
    s["type_label"] = TYPE_LABELS.get(s["type_code"], s["type_code"])
    return {
        "scrutin": s,
        **map_context(conn, s),
        **queries.scrutin_neighbors(conn, s["id"], **filters),
    }


@router.get("/carte")
def vote_map_page(
    request: Request,
    conn: Conn,
    scrutin: str | None = None,
    q: str | None = None,
    type: str | None = None,
    result: str | None = None,
):
    filters = map_filters(q, type, result)
    data = map_scrutin(conn, scrutin, filters)
    total, rows = queries.list_scrutins(conn, **filters, limit=PAGE_SIZE)
    query = {"q": filters["q"], "type": filters["type_code"], "result": filters["result"]}
    return render(
        request,
        conn,
        "map.html",
        **data,
        s=data["scrutin"],
        scrutins=rows,
        total=total,
        page_size=PAGE_SIZE,
        q=filters["q"] or "",
        type=filters["type_code"] or "",
        result=filters["result"] or "",
        filter_query=urlencode({k: v for k, v in query.items() if v}),
    )


@router.get("/carte/donnees", response_class=JSONResponse)
def vote_map_data(
    conn: Conn,
    scrutin: str,
    q: str | None = None,
    type: str | None = None,
    result: str | None = None,
):
    """What the map page's script needs to show another scrutin."""
    data = map_scrutin(conn, scrutin, map_filters(q, type, result))
    return {
        "scrutin": data["scrutin"],
        "seats": data["seats"],
        "counts": data["seat_counts"],
        "prev": data["prev"],
        "next": data["next"],
    }


def map_context(conn, scrutin: dict) -> dict:
    """The seats of a scrutin for the map, and the counts shown in its legend."""
    seats = queries.scrutin_seats(conn, scrutin["id"]) or []
    counts = dict.fromkeys(MAP_LEGEND, 0)
    for seat in seats:
        counts[seat["position"]] += 1
    counts["vacant"] = SEATS - len(seats)
    return {"seats": seats, "seat_counts": counts}


@router.get("/deputes")
def deputies(
    request: Request,
    conn: Conn,
    q: str | None = None,
    group: str | None = None,
    all: bool = False,
    page: Page = 1,
):
    total, rows = queries.list_deputies(
        conn,
        q=q,
        group_id=group or None,
        active=None if all else True,
        limit=PAGE_SIZE,
        offset=(page - 1) * PAGE_SIZE,
    )
    return render(
        request,
        conn,
        "deputies.html",
        deputies=rows,
        pages=pages(request, total, page),
        groups=queries.list_groups(conn),
        q=q or "",
        group=group or "",
        all=all,
    )


@router.get("/deputes/{deputy_id}")
def deputy(
    request: Request,
    conn: Conn,
    deputy_id: str,
    position: str | None = None,
    q: str | None = None,
    page: Page = 1,
):
    data = queries.get_deputy(conn, deputy_id)
    if data is None:
        raise HTTPException(404)
    position = position if position in POSITION_LABELS else None
    total, votes = queries.deputy_votes(
        conn,
        deputy_id,
        position=position,
        q=q,
        limit=PAGE_SIZE,
        offset=(page - 1) * PAGE_SIZE,
    )
    return render(
        request,
        conn,
        "deputy.html",
        d=data,
        votes=votes,
        pages=pages(request, total, page),
        position=position or "",
        q=q or "",
    )


@router.get("/groupes")
def groups(request: Request, conn: Conn):
    return render(request, conn, "groups.html", groups=queries.list_groups(conn))


@router.get("/groupes/{group_id}")
def group(request: Request, conn: Conn, group_id: str, page: Page = 1):
    data = queries.get_group(conn, group_id)
    if data is None:
        raise HTTPException(404)
    total, votes = queries.group_votes(
        conn, group_id, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE
    )
    return render(
        request, conn, "group.html", g=data, votes=votes, pages=pages(request, total, page)
    )


@router.get("/a-propos")
def about(request: Request, conn: Conn):
    return render(request, conn, "about.html")
