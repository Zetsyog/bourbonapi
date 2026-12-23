# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import date

from bourbonapi.ingest import Dataset, _fix_unknown_vote_groups
from bourbonapi.parse import Group, GroupMembership, Scrutin, Vote


def test_unknown_vote_group_is_taken_from_membership_on_that_day():
    data = Dataset()
    data.groups = {g: Group(g, g, None, None, None, None) for g in ("PO10", "PO20")}
    data.memberships = [
        GroupMembership("PM1", "PA1", "PO10", None, date(2024, 7, 1), date(2025, 1, 31)),
        GroupMembership("PM2", "PA1", "PO20", None, date(2025, 2, 1), None),
    ]
    data.scrutins = [
        Scrutin("VT1", 1, date(2025, 3, 1), "SPO", "", "adopté", "t", *([None] * 10)),
    ]
    data.votes = [
        Vote("VT1", "PA1", "PO0", "pour", False, None),
        Vote("VT1", "PA9", "PO0", "pour", False, None),  # no membership known
    ]
    _fix_unknown_vote_groups(data)
    assert [v.group_id for v in data.votes] == ["PO20", "PO0"]
