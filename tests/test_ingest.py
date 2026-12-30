# SPDX-License-Identifier: AGPL-3.0-or-later
from contextlib import contextmanager
from datetime import date

import httpx
import pytest

from bourbonapi import ingest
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


def test_download_retries_after_a_dropped_connection(tmp_path, monkeypatch):
    calls = []

    def fake_download_once(url, dest):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("peer closed connection")
        return "2026-01-01T00:00:00+00:00"

    monkeypatch.setattr(ingest, "_download_once", fake_download_once)
    monkeypatch.setattr(ingest.time, "sleep", lambda s: None)
    assert ingest.download("https://example.org/a.zip", tmp_path / "a.zip") == (
        "2026-01-01T00:00:00+00:00"
    )
    assert len(calls) == 2


def test_download_gives_up_after_the_last_attempt(tmp_path, monkeypatch):
    def fake_download_once(url, dest):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(ingest, "_download_once", fake_download_once)
    monkeypatch.setattr(ingest.time, "sleep", lambda s: None)
    with pytest.raises(httpx.ReadTimeout):
        ingest.download("https://example.org/a.zip", tmp_path / "a.zip")


def test_download_rejects_a_maintenance_page_and_keeps_the_cached_zip(tmp_path, monkeypatch):
    # During maintenance the server answers every URL with an HTML page and status 200.
    @contextmanager
    def fake_stream(method, url, **kwargs):
        yield httpx.Response(
            200,
            html="<title>Site en cours de maintenance</title>",
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(ingest.httpx, "stream", fake_stream)
    dest = tmp_path / "a.zip"
    dest.write_bytes(b"previous download")
    with pytest.raises(ingest.NotAZipError, match="text/html"):
        ingest.download("https://example.org/a.zip", dest)
    assert dest.read_bytes() == b"previous download"
    assert list(tmp_path.iterdir()) == [dest]
