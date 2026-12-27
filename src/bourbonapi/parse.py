# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turn the Assemblée nationale's open data JSON into flat rows.

The JSON is converted from XML, so a list with one element is often a plain
object, and empty values are null. Every function here takes the parsed JSON
of one file and is pure, so it can be tested without a database.
"""

from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

# Keys of decompteNominatif / miseAuPoint, mapped to our position values.
POSITIONS = {
    "pours": "pour",
    "pour": "pour",
    "contres": "contre",
    "contre": "contre",
    "abstentions": "abstention",
    "nonVotants": "non_votant",
    "nonVotantsVolontaires": "non_votant_volontaire",
}


@dataclass(frozen=True)
class Group:
    id: str
    name: str
    short_name: str | None
    color: str | None
    date_start: date | None
    date_end: date | None
    legislature: str | None = None


@dataclass(frozen=True)
class Deputy:
    id: str
    civility: str | None
    first_name: str
    last_name: str
    sort_name: str
    birth_date: date | None
    profession: str | None


@dataclass(frozen=True)
class Mandate:
    id: str
    deputy_id: str
    date_start: date
    date_end: date | None
    department: str | None
    department_code: str | None
    constituency: int | None
    cause_start: str | None
    cause_end: str | None
    hemicycle_seat: int | None = None
    legislature: str | None = None


@dataclass(frozen=True)
class GroupMembership:
    id: str
    deputy_id: str
    group_id: str
    role: str | None
    date_start: date
    date_end: date | None
    legislature: str | None = None


@dataclass(frozen=True)
class Scrutin:
    id: str
    number: int
    date: date
    type_code: str
    type_label: str
    result: str
    title: str
    requester: str | None
    dossier_id: str | None
    dossier_title: str | None
    votants: int | None
    exprimes: int | None
    required: int | None
    pour: int | None
    contre: int | None
    abstentions: int | None
    non_votants: int | None
    legislature: str | None = None


@dataclass(frozen=True)
class Vote:
    scrutin_id: str
    deputy_id: str
    group_id: str
    position: str
    by_delegation: bool
    cause: str | None


@dataclass(frozen=True)
class VoteCorrection:
    scrutin_id: str
    deputy_id: str
    intended_position: str
    kind: str


@dataclass
class ActorData:
    deputy: Deputy
    mandates: list[Mandate]
    memberships: list[GroupMembership]


@dataclass
class ScrutinData:
    scrutin: Scrutin
    votes: list[Vote]
    corrections: list[VoteCorrection]


def as_list(value: Any) -> list:
    """XML-to-JSON gives an object for one element and a list for several."""
    if value is None:
        return []
    if isinstance(value, list):
        return [v for v in value if v is not None]
    return [value]


def text(value: Any) -> str | None:
    """A string, or None for null, empty and {"@xsi:nil": "true"} values."""
    if isinstance(value, dict):
        value = value.get("#text")
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def to_int(value: Any) -> int | None:
    value = text(value)
    return int(value) if value is not None else None


def to_date(value: Any) -> date | None:
    value = text(value)
    return date.fromisoformat(value[:10]) if value else None


def iter_votants(entry: Any) -> Iterator[dict]:
    """The voters under a position key: {"votant": obj | [obj]}, null, or a list of those."""
    for item in as_list(entry):
        if isinstance(item, dict):
            for votant in as_list(item.get("votant")):
                if isinstance(votant, dict) and text(votant.get("acteurRef")):
                    yield votant


def _as_set(legislatures: str | Collection[str]) -> Collection[str]:
    return {legislatures} if isinstance(legislatures, str) else legislatures


def parse_group(doc: dict, legislatures: str | Collection[str]) -> Group | None:
    """A political group of one of the legislatures, or None for any other organe."""
    organe = doc.get("organe") or {}
    legislature = text(organe.get("legislature"))
    if organe.get("codeType") != "GP" or legislature not in _as_set(legislatures):
        return None
    dates = organe.get("viMoDe") or {}
    return Group(
        id=text(organe.get("uid")),
        name=text(organe.get("libelle")) or text(organe.get("uid")),
        short_name=text(organe.get("libelleAbrev")) or text(organe.get("libelleAbrege")),
        color=text(organe.get("couleurAssociee")),
        date_start=to_date(dates.get("dateDebut")),
        date_end=to_date(dates.get("dateFin")),
        legislature=legislature,
    )


def parse_actor(doc: dict, legislatures: str | Collection[str]) -> ActorData | None:
    """A deputy of the legislatures, or None if the person sat in none of their seats."""
    legislatures = _as_set(legislatures)
    acteur = doc.get("acteur") or {}
    mandats = [
        m
        for m in as_list((acteur.get("mandats") or {}).get("mandat"))
        if text(m.get("legislature")) in legislatures
    ]
    seats = [m for m in mandats if m.get("typeOrgane") == "ASSEMBLEE"]
    if not seats:
        return None

    deputy_id = text(acteur.get("uid"))
    etat = acteur.get("etatCivil") or {}
    ident = etat.get("ident") or {}
    first_name = text(ident.get("prenom")) or ""
    last_name = text(ident.get("nom")) or ""
    deputy = Deputy(
        id=deputy_id,
        civility=text(ident.get("civ")),
        first_name=first_name,
        last_name=last_name,
        sort_name=text(ident.get("alpha")) or last_name,
        birth_date=to_date((etat.get("infoNaissance") or {}).get("dateNais")),
        profession=text((acteur.get("profession") or {}).get("libelleCourant")),
    )

    mandates = []
    for m in seats:
        place = ((m.get("election") or {}).get("lieu")) or {}
        mandates.append(
            Mandate(
                id=text(m.get("uid")),
                deputy_id=deputy_id,
                date_start=to_date(m.get("dateDebut")),
                date_end=to_date(m.get("dateFin")),
                department=text(place.get("departement")),
                department_code=text(place.get("numDepartement")),
                constituency=to_int(place.get("numCirco")),
                cause_start=text((m.get("election") or {}).get("causeMandat")),
                cause_end=text((m.get("mandature") or {}).get("causeFin")),
                hemicycle_seat=to_int((m.get("mandature") or {}).get("placeHemicycle")),
                legislature=text(m.get("legislature")),
            )
        )

    memberships = []
    for m in mandats:
        if m.get("typeOrgane") != "GP":
            continue
        group_id = text((m.get("organes") or {}).get("organeRef"))
        start = to_date(m.get("dateDebut"))
        if not group_id or not start:
            continue
        memberships.append(
            GroupMembership(
                id=text(m.get("uid")),
                deputy_id=deputy_id,
                group_id=group_id,
                role=text((m.get("infosQualite") or {}).get("codeQualite")),
                date_start=start,
                date_end=to_date(m.get("dateFin")),
                legislature=text(m.get("legislature")),
            )
        )

    return ActorData(deputy=deputy, mandates=mandates, memberships=memberships)


def parse_scrutin(doc: dict) -> ScrutinData:
    s = doc["scrutin"]
    scrutin_id = text(s.get("uid"))
    type_vote = s.get("typeVote") or {}
    objet = s.get("objet") or {}
    dossier = objet.get("dossierLegislatif") or {}
    synthese = s.get("syntheseVote") or {}
    decompte = synthese.get("decompte") or {}

    scrutin = Scrutin(
        id=scrutin_id,
        number=to_int(s.get("numero")),
        date=to_date(s.get("dateScrutin")),
        type_code=text(type_vote.get("codeTypeVote")) or "",
        type_label=text(type_vote.get("libelleTypeVote")) or "",
        result=text((s.get("sort") or {}).get("code")) or "",
        title=text(s.get("titre")) or text(objet.get("libelle")) or "",
        requester=text((s.get("demandeur") or {}).get("texte")),
        dossier_id=text(dossier.get("dossierRef")),
        dossier_title=text(dossier.get("libelle")),
        votants=to_int(synthese.get("nombreVotants")),
        exprimes=to_int(synthese.get("suffragesExprimes")),
        required=to_int(synthese.get("nbrSuffragesRequis")),
        pour=to_int(decompte.get("pour")),
        contre=to_int(decompte.get("contre")),
        abstentions=to_int(decompte.get("abstentions")),
        non_votants=to_int(decompte.get("nonVotants")),
        legislature=text(s.get("legislature")),
    )

    votes: dict[str, Vote] = {}
    groups = ((s.get("ventilationVotes") or {}).get("organe") or {}).get("groupes") or {}
    for groupe in as_list(groups.get("groupe")):
        group_id = text(groupe.get("organeRef"))
        nominatif = (groupe.get("vote") or {}).get("decompteNominatif") or {}
        for key, entry in nominatif.items():
            position = POSITIONS.get(key)
            if position is None:
                continue
            for votant in iter_votants(entry):
                deputy_id = text(votant["acteurRef"])
                votes[deputy_id] = Vote(
                    scrutin_id=scrutin_id,
                    deputy_id=deputy_id,
                    group_id=group_id,
                    position=position,
                    by_delegation=text(votant.get("parDelegation")) == "true",
                    cause=text(votant.get("causePositionVote")),
                )

    corrections: dict[str, VoteCorrection] = {}
    mise_au_point = s.get("miseAuPoint") or {}
    sections: Iterable[tuple[str, dict]] = [
        ("dysfonctionnement", mise_au_point.get("dysfonctionnement") or {}),
        ("mise_au_point", mise_au_point),
    ]
    for kind, section in sections:
        for key, entry in section.items():
            position = POSITIONS.get(key)
            if position is None:
                continue
            for votant in iter_votants(entry):
                deputy_id = text(votant["acteurRef"])
                # A plain mise au point takes precedence over a malfunction entry.
                corrections[deputy_id] = VoteCorrection(
                    scrutin_id=scrutin_id,
                    deputy_id=deputy_id,
                    intended_position=position,
                    kind=kind,
                )

    return ScrutinData(
        scrutin=scrutin, votes=list(votes.values()), corrections=list(corrections.values())
    )
