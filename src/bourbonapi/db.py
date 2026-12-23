# SPDX-License-Identifier: AGPL-3.0-or-later
"""Database connection and schema setup."""

from importlib.resources import files

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def connect(database_url: str) -> psycopg.Connection:
    return psycopg.connect(database_url, row_factory=dict_row)


def make_pool(database_url: str) -> ConnectionPool:
    return ConnectionPool(
        database_url,
        kwargs={"row_factory": dict_row},
        min_size=1,
        max_size=10,
        open=False,
    )


def init_db(conn: psycopg.Connection) -> None:
    schema = files("bourbonapi").joinpath("schema.sql").read_text(encoding="utf-8")
    conn.execute(schema)
    conn.commit()
