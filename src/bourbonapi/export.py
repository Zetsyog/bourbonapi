# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export the database as CSV files in a zip, with the ODbL licence and attribution."""

import io
import zipfile
from importlib.resources import files
from pathlib import Path

import psycopg

from .ingest import TABLES

NOTICE = """BourbonAPI database export
==========================

Exported: {exported_at}
Source data last updated: {ingested_at}
Legislatures: {legislatures}

This database is made available under the Open Database License (ODbL) 1.0:
https://opendatacommons.org/licenses/odbl/1-0/
The full licence text is in LICENSE-DATA.txt.

Any rights in individual contents of the database are licensed under the
Database Contents License: https://opendatacommons.org/licenses/dbcl/1-0/

Source: Assemblée nationale (data.assemblee-nationale.fr), Licence Ouverte 2.0
https://www.etalab.gouv.fr/licence-ouverte-open-licence/

If you publish a database derived from this one, you must:
  - credit BourbonAPI and the Assemblée nationale;
  - publish it under the ODbL.

Only public votes (scrutins publics) record how each deputy voted. Votes by
show of hands are not included.
"""


def _license_text() -> str:
    # Installed package: the licence ships with the wheel. Source checkout: repo root.
    repo_copy = Path(__file__).resolve().parents[2] / "LICENSE-DATA"
    if repo_copy.exists():
        return repo_copy.read_text(encoding="utf-8")
    return files("bourbonapi").joinpath("LICENSE-DATA").read_text(encoding="utf-8")


def export(conn: psycopg.Connection, dest: Path) -> list[str]:
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
    exported_at = conn.execute("SELECT now()::timestamp(0)::text AS t").fetchone()["t"]
    written = []
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "README.txt",
            NOTICE.format(
                exported_at=exported_at,
                ingested_at=meta.get("ingested_at", "unknown"),
                legislatures=meta.get("legislatures", "unknown").replace(",", ", "),
            ),
        )
        zf.writestr("LICENSE-DATA.txt", _license_text())
        for table, _, _ in TABLES:
            buf = io.BytesIO()
            with conn.cursor().copy(
                f"COPY (SELECT * FROM {table} ORDER BY 1) TO STDOUT WITH (FORMAT csv, HEADER)"
                if table != "scrutins"
                else "COPY (SELECT id, number, date, type_code, type_label, result, title, "
                "requester, dossier_id, dossier_title, votants, exprimes, required, pour, "
                "contre, abstentions, non_votants, legislature "
                "FROM scrutins ORDER BY date, number) "
                "TO STDOUT WITH (FORMAT csv, HEADER)"
            ) as copy:
                for chunk in copy:
                    buf.write(chunk)
            zf.writestr(f"{table}.csv", buf.getvalue())
            written.append(f"{table}.csv")
    return written
