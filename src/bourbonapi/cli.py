# SPDX-License-Identifier: AGPL-3.0-or-later
"""Command line: bourbonapi init-db | ingest | export | build-static | serve."""

import argparse
import logging
from pathlib import Path

from .config import get_settings
from .db import connect, init_db


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="bourbonapi")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Create the tables (safe to run again)")

    p_ingest = sub.add_parser("ingest", help="Download the open data and reload the database")
    p_ingest.add_argument(
        "--offline", action="store_true", help="Use the zips already in the cache directory"
    )

    p_export = sub.add_parser("export", help="Export the database as CSV in a zip (ODbL)")
    p_export.add_argument("dest", type=Path, help="Zip file to write")

    p_static = sub.add_parser(
        "build-static",
        help="Write the website as static files (one legislature, no API), e.g. for GitHub Pages",
    )
    p_static.add_argument("dest", type=Path, help="Folder to write (replaced if it is a build)")
    p_static.add_argument(
        "--base-url",
        default="/",
        help="Path the site is served under, e.g. /bourbonapi/ for a GitHub Pages project site",
    )
    p_static.add_argument("--legislature", help="Legislature to publish (default: the latest one)")

    p_serve = sub.add_parser("serve", help="Run the web server")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--reload", action="store_true")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = get_settings()

    if args.command == "serve":
        import uvicorn

        uvicorn.run(
            "bourbonapi.app:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
        return

    with connect(settings.database_url) as conn:
        if args.command == "init-db":
            init_db(conn)
            print("Schema ready")
        elif args.command == "ingest":
            from . import ingest

            init_db(conn)
            data = ingest.run(
                conn,
                settings.legislatures,
                settings.source_urls,
                Path(settings.cache_dir),
                offline=args.offline,
            )
            print(
                f"Loaded {len(data.deputies)} deputies, {len(data.scrutins)} scrutins, "
                f"{len(data.votes)} votes"
            )
        elif args.command == "export":
            from .export import export

            written = export(conn, args.dest)
            print(f"Wrote {args.dest} ({', '.join(written)})")
        elif args.command == "build-static":
            from .static_site import BuildError, build

            try:
                done = build(settings, conn, args.dest, args.base_url, args.legislature)
            except BuildError as err:
                parser.exit(1, f"bourbonapi build-static: {err}\n")
            print(
                f"Wrote {args.dest}: legislature {done['legislature']}, {done['pages']} pages, "
                f"{done['bytes'] / 1e6:.0f} MB, in {done['seconds']} s "
                f"(served under {done['base_url']})"
            )


if __name__ == "__main__":
    main()
