# SPDX-License-Identifier: AGPL-3.0-or-later
"""The static site (bourbonapi build-static), built from the fixtures."""

import json
import re
from pathlib import Path

import pytest

from bourbonapi import queries
from bourbonapi.config import Settings
from bourbonapi.static_site import POSITIONS, BuildError, build, normalize_base_url

BASE = "/bourbonapi/"
LINK = re.compile(r'(?:href|src|action)="([^"]*)"')


@pytest.fixture(scope="module")
def site(loaded_db, tmp_path_factory) -> Path:
    from bourbonapi.db import connect

    out = tmp_path_factory.mktemp("static") / "site"
    with connect(loaded_db) as conn:
        build(Settings(database_url=loaded_db), conn, out, base_url="bourbonapi")
    return out


def page(site: Path, path: str) -> str:
    return (site / path.strip("/") / "index.html").read_text(encoding="utf-8")


def data(site: Path, name: str):
    return json.loads((site / "data" / name).read_text(encoding="utf-8"))


def test_normalize_base_url():
    assert normalize_base_url("") == "/"
    assert normalize_base_url("bourbonapi") == "/bourbonapi/"
    assert normalize_base_url("/bourbonapi/") == "/bourbonapi/"
    assert normalize_base_url("https://example.org/x") == "https://example.org/x/"


def test_pages_and_data_of_the_latest_legislature_only(site):
    assert (site / ".nojekyll").exists()
    assert (site / "404.html").exists()
    assert (site / "static" / "static_site.js").exists()
    for path in ["/", "/scrutins", "/carte", "/deputes", "/groupes", "/groupes/proximite"]:
        assert "<html" in page(site, path), path
    for scrutin in ["VT1", "VT2", "VT3"]:
        assert (site / "scrutins" / scrutin / "index.html").exists()
        assert (site / "data" / "scrutins" / f"{scrutin}.json").exists()
    assert not (site / "scrutins" / "VT16A").exists()
    assert [s[0] for s in data(site, "scrutins.json")["scrutins"]] == ["VT3", "VT2", "VT1"]
    assert sorted(p.name for p in (site / "groupes").iterdir() if p.is_dir()) == [
        "PO10",
        "PO20",
        "proximite",
    ]


def test_every_link_has_the_base_url_and_exists(site):
    for html_file in site.rglob("*.html"):
        for link in LINK.findall(html_file.read_text(encoding="utf-8")):
            if link.startswith(("http://", "https://", "?", "#")):
                continue
            assert link.startswith(BASE), (html_file, link)
            assert "/api/" not in link, (html_file, link)
            target = site / link.removeprefix(BASE).split("?")[0].split("#")[0]
            if link.split("?")[0].endswith("/"):
                target = target / "index.html"
            assert target.exists(), (html_file, link)


def test_no_api_and_no_legislature_picker(site):
    html = page(site, "/scrutins/VT1")
    assert "/api/" not in html
    assert "legislature-picker" not in html
    assert f'data-base="{BASE}"' in html


def test_notices_for_what_the_static_site_leaves_out(site, client):
    assert "static-banner" in page(site, "/")
    assert "static-notice" in page(site, "/scrutins")  # simplified search
    assert "static-notice" in page(site, "/scrutins/VT1")  # no API
    assert 'id="version-statique"' in page(site, "/a-propos")
    for path in ["/", "/scrutins", "/scrutins/VT1", "/a-propos"]:
        html = client.get(path).text
        assert "static-notice" not in html and "static-banner" not in html, path


def test_lists_are_left_to_the_browser(site):
    assert 'data-kind="scrutins"' in page(site, "/scrutins")
    assert 'data-kind="scrutin-votes" data-id="VT1"' in page(site, "/scrutins/VT1")
    assert 'class="vote-map-seats" data-id="VT1"' in page(site, "/scrutins/VT1")


def expand_seats(people: dict, rows: list) -> list[dict]:
    """The seats of a data file as queries.scrutin_seats returns them (as static_site.js)."""
    codes = {v: k for k, v in POSITIONS.items()}
    seats = []
    for row in rows:
        key, hemicycle_seat, d, g, pos, *rest = row
        defaults = [0, None, None]
        deleg, cause, corr = rest + defaults[len(rest) :]
        code, _, constituency = key.rpartition("-")
        dep = people["deputies"][d]
        group = people["groups"][g] if g is not None else None
        seats.append(
            {
                "key": key,
                "department": people["departments"][code],
                "department_code": code,
                "constituency": int(constituency),
                "hemicycle_seat": hemicycle_seat,
                "deputy": {
                    "id": dep[0],
                    "civility": dep[3],
                    "first_name": dep[1],
                    "last_name": dep[2],
                },
                "group": group
                and {"id": group[0], "name": group[1], "short_name": group[2], "color": group[3]},
                "position": codes[pos],
                "by_delegation": bool(deleg),
                "cause": cause,
                "correction": corr and {"intended_position": corr[0], "kind": corr[1]},
            }
        )
    return seats


def test_seat_files_hold_the_seats_of_the_server(site, conn):
    people = data(site, "people.json")
    for scrutin in ["VT1", "VT2", "VT3"]:
        rows = data(site, f"scrutins/{scrutin}.json")["seats"]
        assert expand_seats(people, rows) == queries.scrutin_seats(conn, scrutin), scrutin


def test_deputy_and_group_votes(site, conn):
    index = [s[0] for s in data(site, "scrutins.json")["scrutins"]]
    deputy = data(site, "people.json")["deputies"][0][0]
    _, votes = queries.deputy_votes(conn, deputy, limit=100, legislature="17")
    rows = data(site, f"deputes/{deputy}.json")["votes"]
    assert [index[r[0]] for r in rows] == [v["scrutin"]["id"] for v in votes]
    assert [r[1] for r in rows] == [POSITIONS[v["position"]] for v in votes]

    _, group_votes = queries.group_votes(conn, "PO10")
    rows = data(site, "groupes/PO10.json")["votes"]
    assert [index[r[0]] for r in rows] == [v["scrutin"]["id"] for v in group_votes]


def test_refuses_to_replace_a_folder_that_is_not_a_build(loaded_db, conn, tmp_path):
    (tmp_path / "notes.txt").write_text("keep me")
    with pytest.raises(BuildError):
        build(Settings(database_url=loaded_db), conn, tmp_path)
    assert (tmp_path / "notes.txt").exists()
