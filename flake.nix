# SPDX-License-Identifier: AGPL-3.0-or-later
{
  description = "BourbonAPI: open API and website on the votes of the French Assemblée nationale";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      devShells = forAllSystems (
        pkgs:
        let
          postgres = pkgs.postgresql_17;

          # Starts a local Postgres with its data in $PGDATA, listening only on a
          # Unix socket in $PGHOST (outside the repo: Nix cannot copy sockets).
          pgStart = pkgs.writeShellScriptBin "pg-start" ''
            set -euo pipefail
            mkdir -p "$PGHOST"
            if [ ! -f "$PGDATA/PG_VERSION" ]; then
              ${postgres}/bin/initdb --auth=trust --encoding=UTF8 --locale=C.UTF-8 -U "$USER" "$PGDATA" >/dev/null
            fi
            ${postgres}/bin/pg_ctl status >/dev/null 2>&1 || \
              ${postgres}/bin/pg_ctl start -l "$PGDATA/server.log" \
                -o "-k $PGHOST -h \"\"" -w
            for db in bourbonapi bourbonapi_test; do
              ${postgres}/bin/psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$db'" | grep -q 1 || \
                ${postgres}/bin/createdb "$db"
            done
            echo "Postgres running, socket in $PGHOST"
          '';

          pgStop = pkgs.writeShellScriptBin "pg-stop" ''
            ${postgres}/bin/pg_ctl stop -m fast
          '';
        in
        {
        default = pkgs.mkShell {
          packages = [
            pkgs.python313
            pkgs.uv
            postgres
            pkgs.ruff
            pgStart
            pgStop
          ];

          shellHook = ''
            # Use the Python from this shell instead of letting uv download one.
            export UV_PYTHON="${pkgs.python313}/bin/python3"
            export UV_PYTHON_DOWNLOADS=never

            # Local Postgres: data in the repo (ignored by git), socket in the runtime dir.
            export PGDATA="$PWD/.pgdata"
            export PGHOST="''${XDG_RUNTIME_DIR:-/tmp}/bourbonapi-pg"
            export PGDATABASE=bourbonapi
            export DATABASE_URL="''${DATABASE_URL:-postgresql:///bourbonapi?host=$PGHOST}"
            export TEST_DATABASE_URL="''${TEST_DATABASE_URL:-postgresql:///bourbonapi_test?host=$PGHOST}"

            uv sync --quiet
            source .venv/bin/activate
          '';
        };
        }
      );
    };
}
