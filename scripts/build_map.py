# SPDX-License-Identifier: AGPL-3.0-or-later
# /// script
# requires-python = ">=3.12"
# dependencies = ["shapely>=2.0"]
# ///
"""Build the map of the 577 circonscriptions used on the scrutin pages.

Run by hand when the boundaries change:

    uv run scripts/build_map.py

Source: "Contours géographiques des circonscriptions législatives", data.gouv.fr,
Licence Ouverte 2.0. It covers mainland France and the departments overseas. The
seats of the collectivités d'outre-mer and of the French abroad are drawn as tiles.

Every shape is moved into one flat layout, read by Leaflet with L.CRS.Simple:
mainland France, insets for the overseas departments and for Paris and its inner
suburbs, then the tiles. Output: src/bourbonapi/static/map/circonscriptions.json.
"""

import json
import math
import sys
import urllib.request
from pathlib import Path

import shapely
from shapely.affinity import affine_transform, translate
from shapely.geometry import box, mapping, shape

SOURCE = (
    "https://static.data.gouv.fr/resources/contours-geographiques-des-circonscriptions-"
    "legislatives/20240613-191520/circonscriptions-legislatives-p10.geojson"
)
OUT = Path(__file__).resolve().parent.parent / "src/bourbonapi/static/map/circonscriptions.json"

# Codes of the source file -> codes of the Assemblée nationale data.
DEPARTMENT_CODES = {"ZA": "971", "ZB": "972", "ZC": "973", "ZD": "974", "ZS": "975", "ZM": "976"}
INNER_PARIS = {"75", "92", "93", "94"}

# Layout, in map units (about one degree of latitude on the mainland). y points up.
TOLERANCE = 0.012  # simplification, in map units
PRECISION = 3  # decimals kept
INSETS = [
    # (title, department codes, box: x0, y0, x1, y1)
    ("Guadeloupe", {"971"}, (-4.6, 7.9, -2.4, 9.8)),
    ("Martinique", {"972"}, (-2.2, 7.9, -0.4, 9.8)),
    ("Guyane", {"973"}, (-4.6, 5.6, -2.4, 7.7)),
    ("La Réunion", {"974"}, (-2.2, 5.6, -0.4, 7.7)),
    ("Mayotte", {"976"}, (-4.6, 3.6, -2.4, 5.4)),
    ("Saint-Pierre-et-Miquelon", {"975"}, (-2.2, 3.6, -0.4, 5.4)),
    ("Paris et petite couronne", INNER_PARIS, (10.9, 5.6, 15.1, 9.8)),
]
TILE, STEP = 0.78, 0.9
TILE_GROUPS = [
    # (title, top-left corner, tiles: key, short label, name)
    (
        "Collectivités d'outre-mer",
        (-4.6, 3.0),
        [
            ("977-01", "SB-SM", "Saint-Barthélemy et Saint-Martin"),
            ("986-01", "WF", "Wallis-et-Futuna"),
            ("987-01", "PF 1", "Polynésie française"),
            ("987-02", "PF 2", "Polynésie française"),
            ("987-03", "PF 3", "Polynésie française"),
            ("988-01", "NC 1", "Nouvelle-Calédonie"),
            ("988-02", "NC 2", "Nouvelle-Calédonie"),
        ],
    ),
    (
        "Français établis hors de France",
        (10.9, 5.0),
        [(f"099-{n:02d}", str(n), "Français établis hors de France") for n in range(1, 12)],
    ),
]
TILES_PER_ROW = 4


def equirectangular(geom, lat0: float):
    """Longitude and latitude to flat coordinates, true to scale around lat0."""
    k = math.cos(math.radians(lat0))
    return affine_transform(geom, [k, 0, 0, 1, 0, 0])


def fit(geoms: list, frame: tuple[float, float, float, float], pad: float = 0.15) -> list:
    """Scale and move geoms to fit inside frame, keeping their proportions."""
    x0, y0, x1, y1 = frame
    gx0, gy0, gx1, gy1 = shapely.total_bounds(geoms)
    top = 0.35  # room for the title
    k = min((x1 - x0 - 2 * pad) / (gx1 - gx0), (y1 - y0 - 2 * pad - top) / (gy1 - gy0))
    cx, cy = (x0 + x1) / 2, (y0 + y1 - top) / 2
    gcx, gcy = (gx0 + gx1) / 2, (gy0 + gy1) / 2
    return [affine_transform(g, [k, 0, 0, k, cx - k * gcx, cy - k * gcy]) for g in geoms]


def simplify(geoms: list) -> list:
    """Simplify a set of adjacent shapes without opening gaps between them."""
    geoms = [shapely.make_valid(g) for g in geoms]
    try:
        return list(shapely.coverage_simplify(geoms, TOLERANCE))
    except Exception as e:  # not a clean coverage: simplify one by one
        print(f"coverage_simplify failed ({e}), simplifying shapes one by one", file=sys.stderr)
        return [g.simplify(TOLERANCE, preserve_topology=True) for g in geoms]


def feature(geom, **properties) -> dict:
    geom = shapely.set_precision(geom, 10**-PRECISION)
    return {"type": "Feature", "properties": properties, "geometry": mapping(geom)}


def main() -> None:
    print(f"Downloading {SOURCE}", file=sys.stderr)
    with urllib.request.urlopen(SOURCE) as response:
        source = json.load(response)

    seats = []  # (key, department code, department name, number, geometry)
    for f in source["features"]:
        p = f["properties"]
        dep = DEPARTMENT_CODES.get(p["codeDepartement"], p["codeDepartement"])
        number = int(p["codeCirconscription"][-2:])
        key = f"{dep}-{number:02d}"
        seats.append((key, dep, p["nomDepartement"], number, shape(f["geometry"])))

    features = []

    def add(group: list, geoms: list, **extra) -> None:
        for (key, _dep, name, number, _shape), geom in zip(group, simplify(geoms), strict=True):
            features.append(feature(geom, key=key, department=name, number=number, **extra))

    # Mainland and Corsica, moved so that the map starts near (0, 0).
    overseas = set().union(*(codes for _, codes, _ in INSETS if codes != INNER_PARIS))
    mainland = [s for s in seats if s[1] not in overseas]
    geoms = [equirectangular(s[4], 46.5) for s in mainland]
    x0, y0, _, _ = shapely.total_bounds(geoms)
    geoms = [translate(g, -x0, -y0) for g in geoms]
    add(mainland, geoms)

    frames, titles = [], []
    for title, codes, frame in INSETS:
        group = [s for s in seats if s[1] in codes]
        lat0 = shapely.total_bounds([s[4] for s in group])[[1, 3]].mean()
        add(group, fit([equirectangular(s[4], lat0) for s in group], frame), inset=True)
        frames.append({"title": title, "box": frame})

    for title, (x, y), tiles in TILE_GROUPS:
        titles.append({"title": title, "x": x, "y": y})
        for i, (key, label, name) in enumerate(tiles):
            tx = x + (i % TILES_PER_ROW) * STEP
            ty = y - 0.45 - (i // TILES_PER_ROW) * STEP
            number = key.split("-")[1]
            features.append(
                feature(
                    box(tx, ty - TILE, tx + TILE, ty),
                    key=key,
                    department=name,
                    number=int(number),
                    tile=label,
                )
            )

    keys = {f["properties"]["key"] for f in features}
    assert len(keys) == 577, f"expected 577 circonscriptions, got {len(keys)}"

    OUT.parent.mkdir(parents=True, exist_ok=True)
    out = {
        "type": "FeatureCollection",
        "layout": {"frames": frames, "titles": titles},
        "features": features,
    }
    OUT.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(f"Wrote {OUT} ({OUT.stat().st_size // 1024} KiB)", file=sys.stderr)


if __name__ == "__main__":
    main()
