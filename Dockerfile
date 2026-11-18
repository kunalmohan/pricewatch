# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

WORKDIR /app

# Optional extras, chosen at build time:
#   docker build --build-arg EXTRAS=stealth .            # TLS-impersonating fetcher
#   docker build --build-arg EXTRAS=stealth,browser \
#                --build-arg INSTALL_BROWSER=true .      # + headless Chromium
ARG EXTRAS=""
ARG INSTALL_BROWSER="false"

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install ".${EXTRAS:+[$EXTRAS]}" \
    && if [ "$INSTALL_BROWSER" = "true" ]; then playwright install --with-deps chromium; fi

# Run as an unprivileged user; state (SQLite DB, browser cookies) lives in /data.
RUN useradd --create-home --uid 1000 pricewatch \
    && mkdir -p /data && chown pricewatch /data
USER pricewatch
VOLUME ["/data"]

ENV PRICEWATCH_CONFIG=/config/sites.yaml \
    DATABASE_URL=sqlite:////data/pricewatch.db
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')" || exit 1

ENTRYPOINT ["pricewatch"]
CMD ["serve", "--host", "0.0.0.0"]
