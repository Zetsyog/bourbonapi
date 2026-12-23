# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Image for the API, the website and the daily ingest.
#   docker build -t bourbonapi .
#   docker run --rm -e DATABASE_URL=... -p 8000:8000 bourbonapi           # serve
#   docker run --rm -e DATABASE_URL=... bourbonapi ingest                  # one-off ingest

ARG PYTHON_VERSION=3.13

FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:${PYTHON_VERSION}-slim AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Dependencies first, so that this layer is cached while only the code changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY README.md LICENSE LICENSE-DATA ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable


FROM python:${PYTHON_VERSION}-slim

ARG TARGETARCH
ARG SUPERCRONIC_VERSION=v0.2.52
ARG SUPERCRONIC_SHA256_amd64=e618162b8c48b42027460defcfebf68349011c99c65e263a9965623a035be48f
ARG SUPERCRONIC_SHA256_arm64=24b5a952bd025cb4d49f900b9c68e3d7c525e155296b08457cb9bc6514be2a1d

LABEL org.opencontainers.image.title="BourbonAPI" \
      org.opencontainers.image.description="Open API and website on the votes of the French Assemblée nationale" \
      org.opencontainers.image.source="https://github.com/Zetsyog/bourbonapi" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"

# supercronic runs the daily ingest in the `ingest` service of docker-compose.yml.
ADD --chmod=755 \
    https://github.com/aptible/supercronic/releases/download/${SUPERCRONIC_VERSION}/supercronic-linux-${TARGETARCH} \
    /usr/local/bin/supercronic
RUN eval "sum=\$SUPERCRONIC_SHA256_${TARGETARCH}" \
    && echo "${sum}  /usr/local/bin/supercronic" | sha256sum -c -

RUN useradd --system --create-home --uid 1000 bourbon \
    && mkdir /data && chown bourbon:bourbon /data

COPY --from=builder /app/.venv /app/.venv
COPY docker/crontab /etc/bourbonapi/crontab

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    BOURBONAPI_CACHE=/data

USER bourbon
WORKDIR /data
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/meta', timeout=4)"]

ENTRYPOINT ["bourbonapi"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
