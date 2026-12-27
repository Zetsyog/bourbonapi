# BourbonAPI

An open API and website to see how the deputies of the French Assemblée nationale vote.

A static version of the website (latest legislature, no API) is online at **[assemblee.cunebeta.ovh](https://assemblee.cunebeta.ovh/)**.

> **Note:** only *scrutins publics* record how each deputy voted. Most votes
> in the Assemblée are by show of hands (*à main levée*) and leave no
> individual record, so they cannot appear here.

## Screenshots

The map of the scrutins: each circonscription takes the colour of its deputy's vote.

![Map of a scrutin, coloured by each deputy's vote](docs/screenshots/carte.png)

| A scrutin, broken down by group | The hemicycle of the same scrutin |
| --- | --- |
| ![Scrutin page with the result and the vote of each group](docs/screenshots/scrutin.png) | ![Schematic hemicycle, one dot per deputy, coloured by vote](docs/screenshots/hemicycle.png) |

A deputy's page, with their participation, their loyalty to their group and every vote:

![Deputy page with statistics and the list of votes](docs/screenshots/depute.png)

## Data source

Source : Assemblée nationale ([data.assemblee-nationale.fr](https://data.assemblee-nationale.fr)),
under the [Licence Ouverte / Open Licence 2.0](https://www.etalab.gouv.fr/licence-ouverte-open-licence/).
The site, the API and every export show the date of the last update.

## Licences

| What | Licence | File |
| --- | --- | --- |
| Source code | [GNU AGPL v3.0 or later](https://www.gnu.org/licenses/agpl-3.0.html) | [LICENSE](LICENSE) |
| BourbonAPI database and exports (dumps, API data) | [ODC Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/) | [LICENSE-DATA](LICENSE-DATA) |
| Upstream data from the Assemblée nationale | Licence Ouverte 2.0 (Etalab) | — |

What this means in practice:

- **Code:** if you distribute a modified version, or run one that other people use over a network (a public website or API), you must publish its full source code under the AGPL.
- **Data:** you may reuse the database for any purpose, commercial use included. You must credit BourbonAPI and the Assemblée nationale. Any database you publish that is derived from ours must also be under the ODbL.

## Development

The Nix flake provides Python 3.13, uv, Postgres 17 and ruff. Entering the shell installs the Python dependencies into `.venv`.

```sh
nix develop          # the flake files must be tracked by git (git add) for this to work
pg-start             # local Postgres: data in .pgdata/, socket in $XDG_RUNTIME_DIR
bourbonapi ingest    # download the open data and load it (about two minutes)
bourbonapi serve     # http://127.0.0.1:8000, API docs at /api/docs
pytest               # tests (use the bourbonapi_test database)
pg-stop
```

Without Nix, you need Python 3.12 or later, [uv](https://docs.astral.sh/uv/) and a Postgres server with the `unaccent` extension. Set `DATABASE_URL` (and `TEST_DATABASE_URL` for the tests), then run `uv sync`.

Commands:

| Command | What it does |
| --- | --- |
| `bourbonapi ingest` | Downloads the votes and the deputies files, then replaces all data in one transaction. Run it daily, for example from cron. |
| `bourbonapi ingest --offline` | Reloads from the zips already downloaded to `data/`. |
| `bourbonapi export out.zip` | Writes every table as CSV, with the ODbL text and the attribution notice. |
| `bourbonapi serve` | Runs the API and the website. |
| `bourbonapi build-static site/ --base-url /bourbonapi/` | Writes the website as static files for a host without Python or Postgres, such as GitHub Pages: the latest legislature only (or `--legislature`), no API, and a simpler keyword search. Each page that lacks a feature says so. About 320 MB and 5 minutes for the 17th legislature. |

The map of the circonscriptions (`src/bourbonapi/static/map/circonscriptions.json`) is built once from the data.gouv.fr contours by `uv run scripts/build_map.py`. Rerun it only if the boundaries change. On NixOS, the shapely wheel it installs needs `LD_LIBRARY_PATH=$(nix build --no-link --print-out-paths nixpkgs#stdenv.cc.cc.lib)/lib`.

The screenshots in `docs/screenshots/` are taken by `uv run scripts/screenshots.py` from a running instance with data. It needs Firefox and geckodriver (see the script for options).

Settings (environment variables): `DATABASE_URL`, `BOURBONAPI_SOURCE_URL` (the public link to this instance's source code, shown in the footer, as the AGPL requires), `BOURBONAPI_LEGISLATURES` (the legislatures to load, comma-separated, default `16,17`; the open data has no scrutins file for the 15th at the same address) and `BOURBONAPI_CACHE` (download folder, default `data/`).

Every page and API list shows one legislature at a time, the latest by default; pick another with `?legislature=16` or the selector in the header. Group statistics (participation, and how often two groups take the same majority position) are computed at the end of each ingest: see `/groupes/proximite`, `/api/v1/groups/{id}/stats` and `/api/v1/groups/agreement`. Votes of the Congrès, where the senators vote too, are not loaded.

## Deployment (Docker)

`docker-compose.yml` runs three services: Postgres 17 (`db`), the API and website (`web`), and `ingest`. `ingest` loads the data when it starts and then every day at 06:00, Paris time (see `docker/crontab`).

```sh
cat > .env <<'EOF'
POSTGRES_PASSWORD=change-me
# The public link to the code of this instance (required by the AGPL if you changed it)
BOURBONAPI_SOURCE_URL=https://github.com/Zetsyog/bourbonapi
# PORT=8000
EOF
docker compose up -d --build
docker compose logs -f ingest    # the first load takes a few minutes
```

The site listens on `127.0.0.1:8000` only, so put a reverse proxy (Caddy, nginx…) in front for TLS. It trusts the proxy's `X-Forwarded-*` headers.

Other commands:

| Command | What it does |
| --- | --- |
| `docker compose exec ingest bourbonapi ingest` | Reloads the data now. |
| `docker compose run --rm web export /data/out.zip` | Writes the export to the container's `/data` (mount a volume to keep it). |

The image works on its own too: `docker build -t bourbonapi .`, then `docker run -e DATABASE_URL=... -p 8000:8000 bourbonapi`. Any command can follow the image name, for example `bourbonapi ingest`. The database needs the `unaccent` extension, which the official Postgres image includes.

## Static site (GitHub Pages)

`.github/workflows/pages.yml` publishes the website, without the API, on GitHub Pages. Every day at 05:30 UTC, on each push to `main`, and on demand, it:

1. starts a throwaway Postgres;
2. runs `bourbonapi ingest`;
3. builds the site with `bourbonapi build-static` (the latest legislature only);
4. deploys it to [assemblee.cunebeta.ovh](https://assemblee.cunebeta.ovh/).

To turn it on in a fork, set *Settings → Pages → Build and deployment → Source* to **GitHub Actions**. The site is then at `https://<user>.github.io/<repository>/`. With a custom domain, the workflow builds for the root of the domain on its own.

The static site has no API, no earlier legislatures and a simpler keyword search. Each page that lacks a feature says so. Deploy with Docker for the full version.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). All commits must be signed off (DCO).
