# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings, read from environment variables."""

import os
from dataclasses import dataclass, field

LEGISLATURE = "17"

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


def _default_urls(legislature: str) -> dict[str, str]:
    base = f"{OPEN_DATA_BASE}/{legislature}"
    return {
        "scrutins": f"{base}/loi/scrutins/Scrutins.json.zip",
        # The full history, so that deputies who left the Assemblée are included.
        "amo": (
            f"{base}/amo/tous_acteurs_mandats_organes_xi_legislature/"
            "AMO30_tous_acteurs_tous_mandats_tous_organes_historique.json.zip"
        ),
    }


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: os.environ.get("DATABASE_URL", "postgresql:///bourbonapi")
    )
    legislature: str = LEGISLATURE
    # Where the source code of the running instance is published (AGPL section 13).
    source_code_url: str = field(
        default_factory=lambda: os.environ.get(
            "BOURBONAPI_SOURCE_URL", "https://github.com/Zetsyog/bourbonapi"
        )
    )
    cache_dir: str = field(default_factory=lambda: os.environ.get("BOURBONAPI_CACHE", "data"))

    @property
    def source_urls(self) -> dict[str, str]:
        return _default_urls(self.legislature)


def get_settings() -> Settings:
    return Settings()
