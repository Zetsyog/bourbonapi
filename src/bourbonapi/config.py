# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings, read from environment variables."""

import os
from dataclasses import dataclass, field

# Legislatures loaded by default (BOURBONAPI_LEGISLATURES=16,17).
LEGISLATURES = ("16", "17")

OPEN_DATA_BASE = "https://data.assemblee-nationale.fr/static/openData/repository"

DATA_LICENSE = {
    "name": "ODbL-1.0",
    "url": "https://opendatacommons.org/licenses/odbl/1-0/",
}
SOURCE = {
    "name": "Assemblée nationale",
    "url": "https://data.assemblee-nationale.fr",
    "license": "Licence Ouverte 2.0",
    "license_url": "https://www.etalab.gouv.fr/licence-ouverte-open-licence/",
}


def _default_urls(legislatures: tuple[str, ...]) -> dict[str, str]:
    """The AMO file ("amo") and one scrutins file per legislature ("scrutins_17", ...)."""
    latest = max(legislatures, key=int)
    urls = {
        # The full history of every legislature, so one file is enough.
        "amo": (
            f"{OPEN_DATA_BASE}/{latest}/amo/tous_acteurs_mandats_organes_xi_legislature/"
            "AMO30_tous_acteurs_tous_mandats_tous_organes_historique.json.zip"
        ),
    }
    for legislature in legislatures:
        urls[f"scrutins_{legislature}"] = (
            f"{OPEN_DATA_BASE}/{legislature}/loi/scrutins/Scrutins.json.zip"
        )
    return urls


def cache_name(name: str, url: str) -> str:
    """The file name of a download in the cache. Every scrutins zip has the same name."""
    filename = url.rsplit("/", 1)[-1]
    if name.startswith("scrutins_"):
        stem, _, ext = filename.partition(".")
        return f"{stem}-{name.removeprefix('scrutins_')}.{ext}"
    return filename


def _legislatures_from_env() -> tuple[str, ...]:
    value = os.environ.get("BOURBONAPI_LEGISLATURES")
    if not value:
        return LEGISLATURES
    legislatures = tuple(sorted({v.strip() for v in value.split(",") if v.strip()}, key=int))
    return legislatures or LEGISLATURES


@dataclass(frozen=True)
class StaticMode:
    """The app renders pages for the static site (bourbonapi build-static).

    base_url: where the site is served, with a leading and a trailing slash.
    legislature: the only legislature published.
    groups: the ids of the groups that have a page.
    """

    base_url: str
    legislature: str
    groups: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: os.environ.get("DATABASE_URL", "postgresql:///bourbonapi")
    )
    legislatures: tuple[str, ...] = field(default_factory=_legislatures_from_env)
    # Where the source code of the running instance is published (AGPL section 13).
    source_code_url: str = field(
        default_factory=lambda: os.environ.get(
            "BOURBONAPI_SOURCE_URL", "https://github.com/Zetsyog/bourbonapi"
        )
    )
    cache_dir: str = field(default_factory=lambda: os.environ.get("BOURBONAPI_CACHE", "data"))
    # Set only while build-static renders the pages.
    static: StaticMode | None = None

    @property
    def source_urls(self) -> dict[str, str]:
        return _default_urls(self.legislatures)


def get_settings() -> Settings:
    return Settings()
