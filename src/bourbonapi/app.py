# SPDX-License-Identifier: AGPL-3.0-or-later
"""FastAPI application."""

from contextlib import asynccontextmanager
from importlib.resources import files

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from . import __version__, api, web
from .config import DATA_LICENSE, Settings, get_settings
from .db import make_pool

DESCRIPTION = f"""
How the deputies of the French Assemblée nationale vote, in the public votes
(*scrutins publics*). Votes by show of hands record no individual positions and
are not included.

**Data licence:** [{DATA_LICENSE["name"]}]({DATA_LICENSE["url"]}). You may reuse
the data for any purpose. Credit BourbonAPI and the Assemblée nationale, and
publish any database derived from it under the ODbL.

**Source:** Assemblée nationale, [data.assemblee-nationale.fr](https://data.assemblee-nationale.fr),
Licence Ouverte 2.0. Each response gives the date of the last update in `meta.updated_at`.

**Code licence:** AGPL-3.0-or-later.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    pool = make_pool(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool.open()
        try:
            yield
        finally:
            pool.close()

    app = FastAPI(
        title="BourbonAPI",
        version=__version__,
        description=DESCRIPTION,
        license_info={"name": "AGPL-3.0-or-later", "identifier": "AGPL-3.0-or-later"},
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.pool = pool

    @app.middleware("http")
    async def license_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/v1"):
            response.headers["Link"] = f'<{DATA_LICENSE["url"]}>; rel="license"'
            response.headers["X-Data-License"] = DATA_LICENSE["name"]
        return response

    # The map of the circonscriptions is about 500 KB of JSON, a quarter once compressed.
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    app.include_router(api.router)
    app.include_router(web.router)
    if settings.static:
        app.include_router(web.static_router)
    app.mount(
        "/static",
        StaticFiles(directory=str(files("bourbonapi").joinpath("static"))),
        name="static",
    )
    return app
