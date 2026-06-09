# Contributing to FinEventa

Thanks for your interest in contributing. FinEventa is a self-hosted,
bring-your-own-keys financial event API. Contributions of all kinds are welcome:
bug reports, documentation, new source adapters, SDK and MCP improvements, and
tests.

## Repository layout

This is a monorepo with independently testable packages, each with its own CI job:

- `api/` -- the FastAPI service, Celery workers, and source adapters.
- `mcp-server/` -- the `fineventa-mcp` Model Context Protocol server.
- `sdk/` -- the `fineventa-sdk` Python client (sync + async).
- `recipes/` -- self-contained examples (Telegram bot, analysis notebook, RAG).

## Local setup

Prerequisites: Docker, Docker Compose, and Python 3.12+.

```bash
git clone https://github.com/yigitbuyuktunaa/borsadata.git
cd borsadata
cp .env.example .env          # set ANTHROPIC_API_KEY at minimum
docker compose up -d          # postgres + redis + api + worker
docker compose exec api alembic upgrade head
```

See [`docs/local-development.md`](docs/local-development.md) for migrations, seed
data, the worker, and troubleshooting.

## Tests, lint, and types

Each package is checked in CI with `ruff`, `mypy`, and `pytest`. Run the same
checks locally before opening a pull request. For the API:

```bash
cd api
ruff format --check .
ruff check .
mypy app/
pytest -q          # DB-backed tests need the compose Postgres + Redis running
```

The `mcp-server/`, `sdk/`, and each `recipes/*` package follow the same
`ruff` + `mypy` + `pytest` pattern from their own directory.

## Pull requests

- Branch from `main` (e.g. `feat/short-description` or `fix/short-description`).
  `main` is protected; changes land via squash merge.
- Keep pull requests focused and reasonably small. Large changes are easier to
  review when split (for example: schema migration, then logic, then endpoint).
- Use [Conventional Commits](https://www.conventionalcommits.org/) for the title,
  e.g. `feat(api): add X`, `fix(sdk): handle Y`, `docs: update Z`. Scopes used in
  this repo include `api`, `db`, `ai`, `sdk`, `mcp`, `recipes`, `docs`, `infra`.
- Add or update tests for any behavior change. Schema changes require an Alembic
  migration with a verified up/down round-trip.
- CI must be green before a pull request is merged.

## Adding a new source adapter

The ingestion layer uses a `SourceAdapter` ABC and a registry gated by env flags.
To add a source: create `api/app/services/sources/{name}.py`, register it in
`api/app/services/sources/registry.py`, add an `enrich_{name}_v1.txt` prompt, a
config setting + validator, a fixture, and tests. See the existing SEC EDGAR and
TCMB EVDS adapters for the pattern. Always send credentials in headers, never in
query strings.

## Reporting bugs and requesting features

Open an issue using the templates under `.github/ISSUE_TEMPLATE/`. For security
issues, follow [`SECURITY.md`](SECURITY.md) instead of opening a public issue.
