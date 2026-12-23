# SPDX-License-Identifier: AGPL-3.0-or-later
"""REST API, under /api/v1. Every response carries the data licence and source."""

from datetime import date
from typing import Annotated, Generic, Literal, TypeVar

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import queries
from .config import DATA_LICENSE, SOURCE

T = TypeVar("T")

Position = Literal["pour", "contre", "abstention", "non_votant"]
IntendedPosition = Literal["pour", "contre", "abstention", "non_votant", "non_votant_volontaire"]


# Response models


class License(BaseModel):
    name: str
    url: str


class Source(BaseModel):
    name: str
    url: str
    license: str
    license_url: str


class Meta(BaseModel):
    license: License
    source: Source
    updated_at: str | None = None
    last_scrutin_date: str | None = None
    total: int | None = None
    limit: int | None = None
    offset: int | None = None


class Envelope(BaseModel, Generic[T]):
    data: T
    meta: Meta


class GroupRef(BaseModel):
    id: str
    name: str
    short_name: str | None
    color: str | None


class DeputySummary(BaseModel):
    id: str
    civility: str | None
    first_name: str
    last_name: str
    group: GroupRef | None
    department: str | None
    department_code: str | None
    constituency: int | None
    active: bool


class MandateOut(BaseModel):
    id: str
    date_start: date
    date_end: date | None
    department: str | None
    department_code: str | None
    constituency: int | None
    cause_start: str | None
    cause_end: str | None
    hemicycle_seat: int | None = Field(None, description="Seat number in the hemicycle")


class MembershipOut(BaseModel):
    group: GroupRef
    role: str | None
    date_start: date
    date_end: date | None


class DeputyStats(BaseModel):
    pour: int
    contre: int
    abstention: int
    non_votant: int
    scrutins_during_mandate: int
    participation_rate: float | None
    group_agreement_rate: float | None


class DeputyDetail(DeputySummary):
    birth_date: date | None
    profession: str | None
    mandates: list[MandateOut]
    groups: list[MembershipOut]
    stats: DeputyStats


class ScrutinSummary(BaseModel):
    id: str
    number: int
    date: date
    type_code: str
    type_label: str
    result: str
    title: str
    dossier_id: str | None
    dossier_title: str | None
    pour: int | None
    contre: int | None
    abstentions: int | None


class ScrutinRef(BaseModel):
    id: str
    number: int
    date: date
    type_code: str
    title: str
    result: str


class Correction(BaseModel):
    """The deputy said afterwards they meant to vote this way. The result is unchanged."""

    intended_position: IntendedPosition
    kind: Literal["mise_au_point", "dysfonctionnement"]


class DeputyVote(BaseModel):
    scrutin: ScrutinRef
    position: Position
    by_delegation: bool
    cause: str | None
    correction: Correction | None


class Counts(BaseModel):
    pour: int
    contre: int
    abstention: int
    non_votant: int


class GroupBreakdown(BaseModel):
    group: GroupRef
    counts: Counts
    majority: Position | None


class DeputyRef(BaseModel):
    id: str
    civility: str | None
    first_name: str
    last_name: str


class ScrutinVote(BaseModel):
    deputy: DeputyRef
    group: GroupRef
    position: Position
    by_delegation: bool
    cause: str | None
    correction: Correction | None


class ScrutinDetail(ScrutinSummary):
    requester: str | None
    votants: int | None
    exprimes: int | None
    required: int | None
    non_votants: int | None
    groups: list[GroupBreakdown]
    votes: list[ScrutinVote]


class ScrutinSeat(BaseModel):
    """A circonscription and how the deputy who held it on the day voted."""

    key: str
    department: str | None
    department_code: str
    constituency: int
    hemicycle_seat: int | None = Field(None, description="Seat number in the hemicycle")
    deputy: DeputyRef
    group: GroupRef | None
    position: Literal["pour", "contre", "abstention", "non_votant", "absent"]
    by_delegation: bool
    cause: str | None
    correction: Correction | None


class GroupOut(BaseModel):
    id: str
    name: str
    short_name: str | None
    color: str | None
    date_start: date | None
    date_end: date | None


class GroupWithCount(GroupOut):
    members: int


class GroupDetail(GroupOut):
    members: list[DeputySummary]


class GroupVote(BaseModel):
    scrutin: ScrutinRef
    counts: Counts
    majority: Position | None


# Dependencies


def get_conn(request: Request):
    with request.app.state.pool.connection() as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]
Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


def envelope(conn: psycopg.Connection, data, total=None, limit=None, offset=None) -> dict:
    stored = queries.get_meta(conn)
    return {
        "data": data,
        "meta": {
            "license": DATA_LICENSE,
            "source": SOURCE,
            "updated_at": stored.get("ingested_at"),
            "last_scrutin_date": stored.get("last_scrutin_date"),
            "total": total,
            "limit": limit,
            "offset": offset,
        },
    }


def not_found(what: str):
    raise HTTPException(status_code=404, detail=f"{what} not found")


router = APIRouter(prefix="/api/v1")


@router.get("/meta", response_model=Envelope[dict], summary="Licence, source and update dates")
def meta(conn: Conn):
    return envelope(conn, queries.get_meta(conn))


@router.get("/deputies", response_model=Envelope[list[DeputySummary]], tags=["deputies"])
def list_deputies(
    conn: Conn,
    q: Annotated[str | None, Query(description="Search by name or department")] = None,
    group: Annotated[str | None, Query(description="Current group id (PO...)")] = None,
    active: Annotated[bool | None, Query(description="Only deputies currently in office")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    total, rows = queries.list_deputies(conn, q, group, active, limit, offset)
    return envelope(conn, rows, total, limit, offset)


@router.get("/deputies/{deputy_id}", response_model=Envelope[DeputyDetail], tags=["deputies"])
def get_deputy(conn: Conn, deputy_id: str):
    deputy = queries.get_deputy(conn, deputy_id)
    if deputy is None:
        not_found("Deputy")
    return envelope(conn, deputy)


@router.get(
    "/deputies/{deputy_id}/votes", response_model=Envelope[list[DeputyVote]], tags=["deputies"]
)
def deputy_votes(
    conn: Conn,
    deputy_id: str,
    position: Position | None = None,
    q: Annotated[str | None, Query(description="Full-text search in the vote titles")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    if conn.execute("SELECT 1 FROM deputies WHERE id = %s", (deputy_id,)).fetchone() is None:
        not_found("Deputy")
    total, rows = queries.deputy_votes(conn, deputy_id, position, q, limit, offset)
    return envelope(conn, rows, total, limit, offset)


@router.get("/groups", response_model=Envelope[list[GroupWithCount]], tags=["groups"])
def list_groups(conn: Conn):
    return envelope(conn, queries.list_groups(conn))


@router.get("/groups/{group_id}", response_model=Envelope[GroupDetail], tags=["groups"])
def get_group(conn: Conn, group_id: str):
    group = queries.get_group(conn, group_id)
    if group is None:
        not_found("Group")
    return envelope(conn, group)


@router.get("/groups/{group_id}/votes", response_model=Envelope[list[GroupVote]], tags=["groups"])
def group_votes(conn: Conn, group_id: str, limit: Limit = 50, offset: Offset = 0):
    if conn.execute("SELECT 1 FROM groups WHERE id = %s", (group_id,)).fetchone() is None:
        not_found("Group")
    total, rows = queries.group_votes(conn, group_id, limit, offset)
    return envelope(conn, rows, total, limit, offset)


@router.get("/scrutins", response_model=Envelope[list[ScrutinSummary]], tags=["scrutins"])
def list_scrutins(
    conn: Conn,
    q: Annotated[str | None, Query(description="Full-text search, accents ignored")] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    type: Annotated[
        Literal["SPO", "SPS", "MOC"] | None,
        Query(description="SPO: ordinary, SPS: solemn, MOC: motion of censure"),
    ] = None,
    result: Literal["adopté", "rejeté"] | None = None,
    dossier: Annotated[str | None, Query(description="Legislative file id (DLR...)")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    total, rows = queries.list_scrutins(
        conn, q, date_from, date_to, type, result, dossier, limit, offset
    )
    return envelope(conn, rows, total, limit, offset)


@router.get("/scrutins/{scrutin_id}", response_model=Envelope[ScrutinDetail], tags=["scrutins"])
def get_scrutin(conn: Conn, scrutin_id: str):
    scrutin = queries.get_scrutin(conn, scrutin_id)
    if scrutin is None:
        not_found("Scrutin")
    return envelope(conn, scrutin)


@router.get(
    "/scrutins/{scrutin_id}/circonscriptions",
    response_model=Envelope[list[ScrutinSeat]],
    tags=["scrutins"],
)
def get_scrutin_seats(conn: Conn, scrutin_id: str):
    """Each circonscription with the deputy who held it on the day of the vote.

    `position` is `absent` when that deputy did not take part. Vacant seats are not
    listed. `key` is `{department_code}-{constituency}`, e.g. `75-03` or `099-05`
    (French abroad).
    """
    seats = queries.scrutin_seats(conn, scrutin_id)
    if seats is None:
        not_found("Scrutin")
    return envelope(conn, seats, total=len(seats))
