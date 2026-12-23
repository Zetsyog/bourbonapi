# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small synthetic open data files, in the same shape as the Assemblée nationale's JSON."""

import json
import zipfile
from pathlib import Path


def votant(acteur, mandat="PM1", delegation=False, cause=None):
    v = {
        "acteurRef": acteur,
        "mandatRef": mandat,
        "parDelegation": "true" if delegation else "false",
        "numPlace": "001",
    }
    if cause:
        v["causePositionVote"] = cause
    return v


def groupe(organe, pours=(), contres=(), abstentions=(), non_votants=()):
    def wrap(votants):
        votants = [votant(v) if isinstance(v, str) else v for v in votants]
        if not votants:
            return None
        # A single voter is an object, not a list.
        return {"votant": votants[0] if len(votants) == 1 else votants}

    return {
        "organeRef": organe,
        "nombreMembresGroupe": "10",
        "vote": {
            "positionMajoritaire": "pour",
            "decompteVoix": {},
            "decompteNominatif": {
                "nonVotants": wrap(non_votants),
                "pours": wrap(pours),
                "contres": wrap(contres),
                "abstentions": wrap(abstentions),
            },
        },
    }


def scrutin(
    uid,
    numero,
    date,
    titre,
    groupes,
    type_code="SPO",
    sort="adopté",
    mise_au_point=None,
    dossier=None,
):
    return {
        "scrutin": {
            "uid": uid,
            "numero": str(numero),
            "legislature": "17",
            "dateScrutin": date,
            "typeVote": {"codeTypeVote": type_code, "libelleTypeVote": "scrutin public ordinaire"},
            "sort": {"code": sort, "libelle": "..."},
            "titre": titre,
            "demandeur": {"texte": "Président du groupe A", "referenceLegislative": None},
            "objet": {"libelle": titre, "dossierLegislatif": dossier, "referenceLegislative": None},
            "modePublicationDesVotes": "DecompteNominatif",
            "syntheseVote": {
                "nombreVotants": "3",
                "suffragesExprimes": "3",
                "nbrSuffragesRequis": "2",
                "decompte": {"nonVotants": "1", "pour": "2", "contre": "1", "abstentions": "0"},
            },
            "ventilationVotes": {"organe": {"organeRef": "PO1", "groupes": {"groupe": groupes}}},
            "miseAuPoint": mise_au_point
            or {
                "nonVotants": [None, None],
                "pours": None,
                "contres": None,
                "abstentions": [None, None],
                "nonVotantsVolontaires": [None, None],
                "dysfonctionnement": {"pour": None, "contre": None},
            },
        }
    }


def acteur(uid, prenom, nom, mandats, civ="M."):
    return {
        "acteur": {
            "uid": {"@xsi:type": "IdActeur_type", "#text": uid},
            "etatCivil": {
                "ident": {"civ": civ, "prenom": prenom, "nom": nom, "alpha": nom},
                "infoNaissance": {"dateNais": "1980-01-01"},
            },
            "profession": {"libelleCourant": "Enseignant"},
            "mandats": {"mandat": mandats if len(mandats) > 1 else mandats[0]},
        }
    }


def seat(uid, start, end=None, legislature="17", dep="Gironde", num="33", circo="1", place=None):
    return {
        "uid": uid,
        "legislature": legislature,
        "typeOrgane": "ASSEMBLEE",
        "dateDebut": start,
        "dateFin": end,
        "infosQualite": {"codeQualite": "membre"},
        "organes": {"organeRef": "PO1"},
        "election": {
            "lieu": {"departement": dep, "numDepartement": num, "numCirco": circo},
            "causeMandat": "élections générales",
        },
        "mandature": {"causeFin": None, "placeHemicycle": place},
    }


def membership(uid, group, start, end=None, legislature="17"):
    return {
        "uid": uid,
        "legislature": legislature,
        "typeOrgane": "GP",
        "dateDebut": start,
        "dateFin": end,
        "infosQualite": {"codeQualite": "Membre"},
        "organes": {"organeRef": group},
    }


def organe(uid, libelle, abrev, legislature="17", code="GP"):
    return {
        "organe": {
            "uid": uid,
            "codeType": code,
            "libelle": libelle,
            "libelleAbrev": abrev,
            "legislature": legislature,
            "couleurAssociee": "#123456",
            "viMoDe": {"dateDebut": "2024-07-18", "dateFin": None},
        }
    }


ACTEURS = [
    acteur(
        "PA1",
        "Alice",
        "Martin",
        [
            seat("PM1", "2024-07-08", place="012"),
            membership("PM11", "PO10", "2024-07-18"),
        ],
        civ="Mme",
    ),
    acteur(
        "PA2",
        "Bruno",
        "Élie",
        [
            seat("PM2", "2024-07-08", dep="Nord", num="59", circo="3", place="420"),
            membership("PM21", "PO10", "2024-07-18", "2025-01-31"),
            membership("PM22", "PO20", "2025-02-01"),
        ],
    ),
    acteur(
        "PA3",
        "Chloé",
        "Durand",
        [
            seat("PM3", "2024-07-08", "2025-01-15", dep="Corse-du-Sud", num="2A"),
            membership("PM31", "PO20", "2024-07-18", "2025-01-15"),
        ],
        civ="Mme",
    ),
    # Only sat in an earlier legislature: must be ignored.
    acteur("PA9", "Old", "Timer", [seat("PM9", "2017-06-21", "2022-06-21", legislature="15")]),
]

ORGANES = [
    organe("PO10", "Groupe A", "GA"),
    organe("PO20", "Groupe B", "GB"),
    organe("PO99", "Groupe ancien", "OLD", legislature="15"),
    organe("PO1", "Assemblée nationale", None, code="ASSEMBLEE"),
]

SCRUTINS = [
    scrutin(
        "VT1",
        1,
        "2024-10-08",
        "l'amendement n° 12 sur la transition énergétique",
        [groupe("PO10", pours=["PA1", "PA2"]), groupe("PO20", contres=["PA3"])],
        dossier={"libelle": "Énergie et climat", "dossierRef": "DLR1"},
    ),
    scrutin(
        "VT2",
        2,
        "2025-03-06",
        "l'ensemble du projet de loi de finances",
        [
            groupe("PO10", pours=["PA1"]),
            groupe("PO20", abstentions=["PA2"], non_votants=[]),
        ],
        type_code="SPS",
        sort="rejeté",
        mise_au_point={
            "nonVotants": [None, None],
            "pours": {"votant": votant("PA2")},
            "contres": None,
            "dysfonctionnement": {"pour": None, "contre": None},
        },
    ),
    scrutin(
        "VT3",
        3,
        "2025-03-07",
        "la motion de censure",
        [groupe("PO10", pours=["PA1"], non_votants=[]), groupe("PO20", contres=["PA2"])],
        type_code="MOC",
        sort="rejeté",
    ),
]
# Make one vote a non-voter presiding the sitting.
SCRUTINS[2]["scrutin"]["ventilationVotes"]["organe"]["groupes"]["groupe"][0]["vote"][
    "decompteNominatif"
]["pours"] = None
SCRUTINS[2]["scrutin"]["ventilationVotes"]["organe"]["groupes"]["groupe"][0]["vote"][
    "decompteNominatif"
]["nonVotants"] = {"votant": votant("PA1", cause="PSE")}


def write_zips(cache_dir: Path) -> None:
    """Write the fixtures as the two zips the ingest job expects."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    amo = cache_dir / "AMO30_tous_acteurs_tous_mandats_tous_organes_historique.json.zip"
    with zipfile.ZipFile(amo, "w") as zf:
        for doc in ACTEURS:
            uid = doc["acteur"]["uid"]["#text"]
            zf.writestr(f"json/acteur/{uid}.json", json.dumps(doc))
        for doc in ORGANES:
            zf.writestr(f"json/organe/{doc['organe']['uid']}.json", json.dumps(doc))
    with zipfile.ZipFile(cache_dir / "Scrutins.json.zip", "w") as zf:
        for doc in SCRUTINS:
            zf.writestr(f"json/{doc['scrutin']['uid']}.json", json.dumps(doc))
