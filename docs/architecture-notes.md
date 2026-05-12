# Architecture Notes -- Sprint 0

## 1. Scraper: httpx + BeautifulSoup now, Playwright deferred to Sprint 2

KAP's listing page renders server-side HTML. httpx + BeautifulSoup handles it
without a headless browser. Playwright is listed as a dependency in README.md but
is NOT installed in pyproject.toml for Sprint 0. If KAP moves any pages to
client-side rendering, add Playwright then. Deferring saves ~200 MB image weight
and avoids Chromium licensing complexity in Docker.

## 2. Alembic uses a synchronous DSN; the app uses asyncpg

Alembic's MigrationContext is synchronous by design. env.py reads DATABASE_URL_SYNC
(psycopg2 DSN) at migration time. If only DATABASE_URL is set, env.py automatically
replaces the asyncpg driver prefix with psycopg2. This means two packages are needed
at migration time (asyncpg for the app, psycopg2-binary for Alembic). psycopg2-binary
is pulled in as an indirect dep of alembic; if the production image size becomes a
concern, switch to the alembic-utils async runner pattern in a future sprint.

## 3. pydantic-settings reads CORS_ALLOWED_ORIGINS as a list

config.py declares CORS_ALLOWED_ORIGINS as list[str]. Pydantic Settings 2.x parses
comma-separated strings from env vars into lists automatically. In .env.example the
value is shown comma-separated. No custom validator is needed.

## 4. Worker Dockerfile installs libpoppler for pdfplumber

pdfplumber depends on pdfminer.six which in turn needs popoppler-cpp at runtime for
some PDF features. The API Dockerfile does not include it (the API layer never parses
PDFs directly). This keeps the API image smaller and the worker image purposeful.

## 5. Celery app module is a placeholder target

Both the Dockerfile.worker CMD and docker-compose.yml reference
app.workers.celery_app. That module does not exist yet; it is created by
backend-dev in Sprint 0 task D. If the worker container starts before that module
exists, it will crash with an ImportError. This is intentional: the worker is
not usable until the Celery app is defined. Do not change the CMD target name
without updating both Dockerfiles and CLAUDE.md.
