# SPDX-License-Identifier: AGPL-3.0-or-later
"""API and web tests against a real Postgres (TEST_DATABASE_URL)."""

import zipfile

from bourbonapi.export import export


def test_every_response_carries_license_and_source(client):
    r = client.get("/api/v1/scrutins")
    assert r.status_code == 200
    assert r.headers["X-Data-License"] == "ODbL-1.0"
    assert 'rel="license"' in r.headers["Link"]
    meta = r.json()["meta"]
    assert meta["license"]["name"] == "ODbL-1.0"
    assert meta["source"]["name"] == "Assemblée nationale"
    assert meta["updated_at"]
    assert meta["last_scrutin_date"] == "2025-03-07"


def test_list_scrutins_newest_first_and_filters(client):
    body = client.get("/api/v1/scrutins").json()
    assert body["meta"]["total"] == 3
    assert [s["id"] for s in body["data"]] == ["VT3", "VT2", "VT1"]

    assert [s["id"] for s in client.get("/api/v1/scrutins?type=SPS").json()["data"]] == ["VT2"]
    assert [s["id"] for s in client.get("/api/v1/scrutins?result=adopté").json()["data"]] == ["VT1"]
    assert [s["id"] for s in client.get("/api/v1/scrutins?dossier=DLR1").json()["data"]] == ["VT1"]
    dates = client.get("/api/v1/scrutins?date_from=2025-01-01&date_to=2025-03-06").json()
    assert [s["id"] for s in dates["data"]] == ["VT2"]


def test_full_text_search_ignores_accents(client):
    for q in ["energetique", "énergétique", "climat"]:
        data = client.get("/api/v1/scrutins", params={"q": q}).json()["data"]
        assert [s["id"] for s in data] == ["VT1"], q


def test_pagination(client):
    body = client.get("/api/v1/scrutins?limit=1&offset=1").json()
    assert [s["id"] for s in body["data"]] == ["VT2"]
    assert (body["meta"]["total"], body["meta"]["limit"], body["meta"]["offset"]) == (3, 1, 1)


def test_scrutin_detail_breaks_down_by_group(client):
    data = client.get("/api/v1/scrutins/VT2").json()["data"]
    groups = {g["group"]["id"]: (g["counts"], g["majority"]) for g in data["groups"]}
    assert groups["PO10"] == ({"pour": 1, "contre": 0, "abstention": 0, "non_votant": 0}, "pour")
    assert groups["PO20"][1] == "abstention"
    bruno = next(v for v in data["votes"] if v["deputy"]["id"] == "PA2")
    assert bruno["position"] == "abstention"
    assert bruno["correction"] == {"intended_position": "pour", "kind": "mise_au_point"}


def test_unknown_ids_return_404(client):
    assert client.get("/api/v1/scrutins/NOPE").status_code == 404
    assert client.get("/api/v1/deputies/NOPE").status_code == 404
    assert client.get("/api/v1/deputies/NOPE/votes").status_code == 404
    assert client.get("/api/v1/groups/NOPE").status_code == 404


def test_list_deputies_search_and_filters(client):
    body = client.get("/api/v1/deputies").json()
    assert [d["id"] for d in body["data"]] == ["PA3", "PA2", "PA1"]  # by last name

    active = client.get("/api/v1/deputies?active=true").json()["data"]
    assert {d["id"] for d in active} == {"PA1", "PA2"}

    # Accents and word order do not matter; departments are searchable.
    for q in ["bruno elie", "Élie Bruno", "nord"]:
        data = client.get("/api/v1/deputies", params={"q": q}).json()["data"]
        assert [d["id"] for d in data] == ["PA2"], q

    group_b = client.get("/api/v1/deputies?group=PO20").json()["data"]
    assert {d["id"] for d in group_b} == {"PA2", "PA3"}


def test_deputy_detail_current_group_and_stats(client):
    d = client.get("/api/v1/deputies/PA2").json()["data"]
    assert d["group"]["id"] == "PO20"
    assert [m["group"]["id"] for m in d["groups"]] == ["PO10", "PO20"]
    assert d["stats"] == {
        "pour": 1,
        "contre": 1,
        "abstention": 1,
        "non_votant": 0,
        "scrutins_during_mandate": 3,
        "participation_rate": 1.0,
        "group_agreement_rate": 1.0,
    }

    alice = client.get("/api/v1/deputies/PA1").json()["data"]["stats"]
    assert alice["participation_rate"] == round(2 / 3, 4)

    # Chloé left in January 2025: only the first vote counts towards participation.
    chloe = client.get("/api/v1/deputies/PA3").json()["data"]
    assert chloe["active"] is False
    assert chloe["stats"]["scrutins_during_mandate"] == 1


def test_deputy_votes(client):
    body = client.get("/api/v1/deputies/PA1/votes").json()
    assert [(v["scrutin"]["id"], v["position"]) for v in body["data"]] == [
        ("VT3", "non_votant"),
        ("VT2", "pour"),
        ("VT1", "pour"),
    ]
    assert body["data"][0]["cause"] == "PSE"
    only_pour = client.get("/api/v1/deputies/PA1/votes?position=pour").json()
    assert only_pour["meta"]["total"] == 2


def test_groups(client):
    groups = {g["id"]: g["members"] for g in client.get("/api/v1/groups").json()["data"]}
    assert groups == {"PO10": 1, "PO20": 1}  # Chloé has left

    votes = client.get("/api/v1/groups/PO20/votes").json()["data"]
    assert [(v["scrutin"]["id"], v["majority"]) for v in votes] == [
        ("VT3", "contre"),
        ("VT2", "abstention"),
        ("VT1", "contre"),
    ]


def test_openapi_documents_the_api(client):
    spec = client.get("/api/openapi.json").json()
    assert "/api/v1/deputies/{deputy_id}/votes" in spec["paths"]
    assert "ODbL" in spec["info"]["description"]


def test_web_pages_render(client):
    for path in [
        "/",
        "/scrutins",
        "/scrutins?q=budget&type=SPS",
        "/scrutins?dossier=DLR1",
        "/scrutins/VT2",
        "/carte",
        "/carte?scrutin=VT1&q=énergie&type=SPO",
        "/deputes",
        "/deputes?all=true",
        "/deputes/PA2",
        "/deputes/PA2?position=pour",
        "/groupes",
        "/groupes/PO10",
        "/a-propos",
    ]:
        r = client.get(path)
        assert r.status_code == 200, path
        assert "ODbL" in r.text, path
        assert "code source" in r.text, path
    assert "souhaitait voter : pour" in client.get("/scrutins/VT2").text
    assert client.get("/scrutins/NOPE").status_code == 404
    assert client.get("/carte?scrutin=NOPE").status_code == 404
    assert 'class="vote-map"' in client.get("/scrutins/VT2").text


def test_export_contains_licence_and_tables(conn, tmp_path):
    dest = tmp_path / "export.zip"
    export(conn, dest)
    with zipfile.ZipFile(dest) as zf:
        names = set(zf.namelist())
        assert {"README.txt", "LICENSE-DATA.txt", "votes.csv", "scrutins.csv"} <= names
        assert "Open Database License" in zf.read("README.txt").decode()
        assert "ODC Open Database License" in zf.read("LICENSE-DATA.txt").decode()
        votes = zf.read("votes.csv").decode().splitlines()
        assert votes[0].startswith("scrutin_id,deputy_id,group_id,position")
        assert len(votes) == 1 + 7


def test_scrutin_circonscriptions(client):
    def seats(scrutin_id):
        body = client.get(f"/api/v1/scrutins/{scrutin_id}/circonscriptions").json()
        return {s["key"]: s for s in body["data"]}

    vt1 = seats("VT1")
    assert {k: (s["deputy"]["id"], s["position"]) for k, s in vt1.items()} == {
        "2A-01": ("PA3", "contre"),
        "33-01": ("PA1", "pour"),
        "59-03": ("PA2", "pour"),
    }

    # Chloé's seat was vacant on the day of VT2; Bruno had changed group.
    vt2 = seats("VT2")
    assert set(vt2) == {"33-01", "59-03"}
    assert vt2["59-03"]["group"]["id"] == "PO20"
    assert vt2["59-03"]["position"] == "abstention"
    assert vt2["59-03"]["correction"] == {"intended_position": "pour", "kind": "mise_au_point"}

    assert seats("VT3")["33-01"]["cause"] == "PSE"
    assert (vt1["33-01"]["hemicycle_seat"], vt1["2A-01"]["hemicycle_seat"]) == (12, None)
    assert client.get("/api/v1/scrutins/NOPE/circonscriptions").status_code == 404


def test_seat_holder_who_did_not_vote_is_absent(conn):
    from bourbonapi import queries

    try:
        conn.execute(
            "INSERT INTO deputies (id, first_name, last_name, sort_name)"
            " VALUES ('PA5', 'Denis', 'Petit', 'Petit')"
        )
        conn.execute(
            "INSERT INTO mandates (id, deputy_id, date_start, department, department_code,"
            " constituency) VALUES ('PM5', 'PA5', '2025-01-16', 'Corse-du-Sud', '2A', 1)"
        )
        conn.execute(
            "INSERT INTO group_memberships (id, deputy_id, group_id, date_start)"
            " VALUES ('PM51', 'PA5', 'PO10', '2025-01-16')"
        )
        seat = {s["key"]: s for s in queries.scrutin_seats(conn, "VT2")}["2A-01"]
        assert seat["deputy"]["id"] == "PA5"
        assert seat["position"] == "absent"
        assert seat["group"]["id"] == "PO10"
        # Before the new deputy took the seat, it was Chloé's.
        assert {s["key"]: s for s in queries.scrutin_seats(conn, "VT1")}["2A-01"]["deputy"][
            "id"
        ] == "PA3"
    finally:
        conn.rollback()


def test_map_has_every_circonscription():
    import json
    import re
    from importlib.resources import files

    from bourbonapi.queries import seat_key

    path = files("bourbonapi").joinpath("static/map/circonscriptions.json")
    keys = [f["properties"]["key"] for f in json.loads(path.read_text())["features"]]
    # Paris and its inner suburbs are drawn twice: on the mainland and in the inset.
    assert len(set(keys)) == 577
    assert all(re.fullmatch(r"(\d\d|2[AB]|\d\d\d)-\d\d", k) for k in keys)
    assert {seat_key("2A", 1), seat_key("099", 11), seat_key("75", 18)} <= set(keys)


def test_map_page_defaults_to_latest_scrutin(client):
    html = client.get("/carte").text
    assert 'name="scrutin" value="VT3"' in html
    assert '<a href="/carte">Carte</a>' in html
    r = client.get("/scrutins/VT2/carte", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "/carte?scrutin=VT2"


def test_map_page_data_and_neighbors(client):
    def data(**params):
        return client.get("/carte/donnees", params=params).json()

    vt2 = data(scrutin="VT2")
    assert (vt2["prev"], vt2["next"]) == ("VT1", "VT3")
    assert vt2["scrutin"]["date_fr"] == "6 mars 2025"
    assert {s["key"] for s in vt2["seats"]} == {"33-01", "59-03"}
    assert vt2["counts"]["vacant"] == 575

    # Previous/next follow the filters of the list.
    solemn = data(scrutin="VT2", type="SPS")
    assert (solemn["prev"], solemn["next"]) == (None, None)
    assert data(scrutin="VT3", q="énergie")["prev"] == "VT1"
    assert client.get("/carte/donnees", params={"scrutin": "NOPE"}).status_code == 404


def test_scrutin_and_map_pages_show_the_hemicycle(client):
    for url in ("/scrutins/VT1", "/carte?scrutin=VT1"):
        html = client.get(url).text
        assert 'class="hemicycle-wrap"' in html
        assert html.count('class="vote-map-seats"') == 1
        assert '"hemicycle_seat": 12' in html
