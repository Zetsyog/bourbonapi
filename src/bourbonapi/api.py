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
    legislature: str | None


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
    excused: int = Field(
        description="Non-votes while presiding the Assemblée or the sitting (not absences)"
    )
    participation_rate: float | None = Field(
        description="Votes cast (pour, contre, abstention) over the scrutins held during the "
        "mandate, excused non-votes left out"
    )
    group_agreement_rate: float | None


class DeputyDetail(DeputySummary):
    """The deputy as they were in `legislature`: seat, group and statistics."""

    birth_date: date | None
    profession: str | None
    legislature: str
    legislatures: list[str] = Field(description="The legislatures in which they held a seat")
    mandates: list[MandateOut]
    groups: list[MembershipOut]
    stats: DeputyStats


class ScrutinSummary(BaseModel):
    id: str
    legislature: str | None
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
    legislature: str | None
    dissolved: bool = Field(description="Ended before the end of its legislature")


class GroupWithCount(GroupOut):
    members: int = Field(
        description="Members in office today, or on the day the group was dissolved"
    )
    participation_rate: float | None


class GroupStats(BaseModel):
    """Votes of the group's members in the scrutins of its legislature.

    Members presiding the Assemblée or the sitting (`excused`) are not counted as absent.
    """

    scrutins: int = Field(description="Scrutins held while the group had members")
    seats: int = Field(description="Seats of the group, added up over the scrutins")
    voted: int = Field(description="Votes cast (pour, contre, abstention) by its members")
    excused: int
    pour: int
    contre: int
    abstention: int
    non_votant: int
    participation_rate: float | None = Field(description="voted / (seats - excused)")
    mean_member_participation_rate: float | None = Field(
        description="Mean of each member's participation while in the group: every member "
        "weighs the same, however long they stayed"
    )
    members_counted: int = Field(description="Members in mean_member_participation_rate")


class GroupRefStatus(GroupRef):
    dissolved: bool = Field(description="Ended before the end of its legislature")


class GroupAgreement(BaseModel):
    """How often the two groups took the same majority position.

    Only scrutins where both groups have a majority position (no tie) are compared.
    """

    group: GroupRefStatus
    compared: int
    same: int
    rate: float | None


class GroupPairAgreement(GroupAgreement):
    other: GroupRefStatus


class GroupDetail(GroupOut):
    members: list[DeputySummary]
    stats: GroupStats
    agreement: list[GroupAgreement] = Field(
        description="The other groups of the legislature, most similar votes first"
    )


class GroupVote(BaseModel):
    scrutin: ScrutinRef
    counts: Counts
    majority: Position | None


# Dependencies


def get_conn(request: Request):
    with request.app.state.pool.connection() as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


def get_legislature(
    request: Request,
    conn: Conn,
    legislature: Annotated[
        str | None, Query(description="Legislature, e.g. 17. Default: the latest one")
    ] = None,
) -> str:
    available = queries.legislatures(conn) or list(request.app.state.settings.legislatures)
    if legislature is None:
        return available[-1]
    if legislature not in available:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown legislature {legislature}, available: {', '.join(available)}",
        )
    return legislature


Legislature = Annotated[str, Depends(get_legislature)]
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
    legislature: Legislature,
    q: Annotated[str | None, Query(description="Search by name or department")] = None,
    group: Annotated[str | None, Query(description="Current group id (PO...)")] = None,
    active: Annotated[bool | None, Query(description="Only deputies currently in office")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    total, rows = queries.list_deputies(conn, legislature, q, group, active, limit, offset)
    return envelope(conn, rows, total, limit, offset)


@router.get("/deputies/{deputy_id}", response_model=Envelope[DeputyDetail], tags=["deputies"])
def get_deputy(
    conn: Conn,
    deputy_id: str,
    legislature: Annotated[
        str | None,
        Query(description="Default, or if they did not sit in it: the latest one they sat in"),
    ] = None,
):
    deputy = queries.get_deputy(conn, deputy_id, legislature)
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
    legislature: Annotated[str | None, Query(description="Default: every legislature")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    if conn.execute("SELECT 1 FROM deputies WHERE id = %s", (deputy_id,)).fetchone() is None:
        not_found("Deputy")
    total, rows = queries.deputy_votes(conn, deputy_id, position, q, limit, offset, legislature)
    return envelope(conn, rows, total, limit, offset)


@router.get("/groups", response_model=Envelope[list[GroupWithCount]], tags=["groups"])
def list_groups(conn: Conn, legislature: Legislature):
    return envelope(conn, queries.list_groups(conn, legislature))


@router.get(
    "/groups/agreement",
    response_model=Envelope[list[GroupPairAgreement]],
    tags=["groups"],
    summary="How often each pair of groups votes the same way",
)
def group_agreement(conn: Conn, legislature: Legislature):
    """One row per ordered pair of groups of the legislature (`group`, `other`).

    `rate` is `same / compared`: the share of scrutins where both groups took the same
    majority position, among those where both had one (no tie).
    """
    rows = queries.group_agreement(conn, legislature)
    return envelope(conn, rows, total=len(rows))


@router.get("/groups/{group_id}", response_model=Envelope[GroupDetail], tags=["groups"])
def get_group(conn: Conn, group_id: str):
    group = queries.get_group(conn, group_id)
    if group is None:
        not_found("Group")
    return envelope(conn, group)


@router.get("/groups/{group_id}/stats", response_model=Envelope[GroupStats], tags=["groups"])
def group_stats(conn: Conn, group_id: str):
    if conn.execute("SELECT 1 FROM groups WHERE id = %s", (group_id,)).fetchone() is None:
        not_found("Group")
    return envelope(conn, queries.group_stats(conn, group_id))


@router.get("/groups/{group_id}/votes", response_model=Envelope[list[GroupVote]], tags=["groups"])
def group_votes(conn: Conn, group_id: str, limit: Limit = 50, offset: Offset = 0):
    if conn.execute("SELECT 1 FROM groups WHERE id = %s", (group_id,)).fetchone() is None:
        not_found("Group")
    total, rows = queries.group_votes(conn, group_id, limit, offset)
    return envelope(conn, rows, total, limit, offset)


@router.get("/scrutins", response_model=Envelope[list[ScrutinSummary]], tags=["scrutins"])
def list_scrutins(
    conn: Conn,
    legislature: Legislature,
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
        conn, legislature, q, date_from, date_to, type, result, dossier, limit, offset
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
