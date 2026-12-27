# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import date

from bourbonapi.parse import as_list, parse_actor, parse_group, parse_scrutin, text

from .fixtures import ACTEURS, ORGANES, SCRUTINS


def test_as_list_handles_xml_quirks():
    assert as_list(None) == []
    assert as_list({"a": 1}) == [{"a": 1}]
    assert as_list([None, {"a": 1}]) == [{"a": 1}]


def test_text_reads_wrapped_and_empty_values():
    assert text({"#text": "PA1"}) == "PA1"
    assert text("  ") is None
    assert text(None) is None


def test_parse_group_keeps_only_groups_of_the_legislature():
    groups = [parse_group(doc, "17") for doc in ORGANES]
    assert [g.id for g in groups if g] == ["PO10", "PO20"]
    assert groups[0].short_name == "GA"
    assert groups[0].color == "#123456"


def test_parse_reads_several_legislatures():
    groups = [g for g in (parse_group(doc, {"16", "17"}) for doc in ORGANES) if g]
    assert [(g.id, g.legislature) for g in groups] == [
        ("PO10", "17"),
        ("PO20", "17"),
        ("PO60", "16"),
        ("PO70", "16"),
    ]
    alice = parse_actor(ACTEURS[0], {"16", "17"})
    assert [(m.id, m.legislature) for m in alice.mandates] == [("PM1", "17"), ("PM1L16", "16")]
    assert [m.legislature for m in alice.memberships] == ["17", "16"]
    assert [m.id for m in parse_actor(ACTEURS[0], "16").mandates] == ["PM1L16"]
    assert parse_scrutin(SCRUTINS[0]).scrutin.legislature == "17"


def test_parse_actor_reads_seats_and_groups():
    actor = parse_actor(ACTEURS[1], "17")
    assert actor.deputy.id == "PA2"
    assert actor.deputy.last_name == "Élie"
    assert actor.deputy.birth_date == date(1980, 1, 1)
    [mandate] = actor.mandates
    assert (mandate.department, mandate.department_code, mandate.constituency) == ("Nord", "59", 3)
    assert mandate.hemicycle_seat == 420
    # Older mandates can have no seat number.
    assert parse_actor(ACTEURS[2], "17").mandates[0].hemicycle_seat is None
    assert [(m.group_id, m.date_end) for m in actor.memberships] == [
        ("PO10", date(2025, 1, 31)),
        ("PO20", None),
    ]


def test_parse_actor_skips_people_without_a_seat_in_the_legislature():
    assert parse_actor(ACTEURS[3], "17") is None
    # A single mandate is an object, not a list.
    assert parse_actor(ACTEURS[3], "15").deputy.id == "PA9"


def test_parse_scrutin_reads_votes_single_and_list():
    data = parse_scrutin(SCRUTINS[0])
    s = data.scrutin
    assert (s.id, s.number, s.date, s.result) == ("VT1", 1, date(2024, 10, 8), "adopté")
    assert (s.dossier_id, s.dossier_title) == ("DLR1", "Énergie et climat")
    assert (s.pour, s.contre, s.abstentions, s.non_votants) == (2, 1, 0, 1)
    votes = {v.deputy_id: (v.group_id, v.position) for v in data.votes}
    assert votes == {"PA1": ("PO10", "pour"), "PA2": ("PO10", "pour"), "PA3": ("PO20", "contre")}
    assert data.corrections == []


def test_parse_scrutin_reads_mises_au_point():
    data = parse_scrutin(SCRUTINS[1])
    [correction] = data.corrections
    assert (correction.deputy_id, correction.intended_position, correction.kind) == (
        "PA2",
        "pour",
        "mise_au_point",
    )


def test_parse_scrutin_reads_non_voting_cause():
    data = parse_scrutin(SCRUTINS[2])
    vote = next(v for v in data.votes if v.deputy_id == "PA1")
    assert (vote.position, vote.cause) == ("non_votant", "PSE")
