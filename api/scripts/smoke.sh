#!/usr/bin/env bash
# FinEventa local smoke test.
# Verifies docker compose stack health + KAP fixture ingest + /v1/health response.
#
# Usage:
#   cd /path/to/BorsaData
#   bash api/scripts/smoke.sh
#
# Environment variables:
#   SMOKE_API_KEY       Optional. If set, also checks /v1/filings/latest and
#                       /v1/kap/notifications with Bearer auth. Skip if unset.
#   SMOKE_KEEP_RUNNING  Set to 1 to leave the stack running after the test.
#                       Default: stack is torn down via trap on exit.
#   SMOKE_API_PORT      Override the API port (default: 8000).
#
# Exit codes:
#   0  All checks passed.
#   1  A check failed after Docker was confirmed running.
#   2  Docker daemon pre-flight failed.

set -euo pipefail

SMOKE_API_PORT="${SMOKE_API_PORT:-8000}"
BASE_URL="http://localhost:${SMOKE_API_PORT}"
HEALTH_URL="${BASE_URL}/v1/health"
FILINGS_URL="${BASE_URL}/v1/filings/latest"
KAP_URL="${BASE_URL}/v1/kap/notifications"
SMOKE_API_KEY="${SMOKE_API_KEY:-}"
SMOKE_KEEP_RUNNING="${SMOKE_KEEP_RUNNING:-0}"

# Colour helpers -- fall back to plain text if terminal does not support it.
RED=""
GREEN=""
YELLOW=""
RESET=""
if [ -t 1 ]; then
  RED="\033[0;31m"
  GREEN="\033[0;32m"
  YELLOW="\033[0;33m"
  RESET="\033[0m"
fi

_pass() { printf "${GREEN}[PASS]${RESET} %s\n" "$1"; }
_fail() { printf "${RED}[FAIL]${RESET} %s\n" "$1" >&2; }
_info() { printf "${YELLOW}[INFO]${RESET} %s\n" "$1"; }

# ---------------------------------------------------------------------------
# Cleanup trap -- docker compose down unless SMOKE_KEEP_RUNNING=1
# ---------------------------------------------------------------------------

_cleanup() {
  if [ "${SMOKE_KEEP_RUNNING}" = "1" ]; then
    _info "SMOKE_KEEP_RUNNING=1 -- stack left running."
  else
    _info "Tearing down docker compose stack..."
    docker compose down --timeout 10 >/dev/null 2>&1 || true
  fi
}

trap _cleanup EXIT

# ---------------------------------------------------------------------------
# Pre-flight: Docker daemon must be running
# ---------------------------------------------------------------------------

_info "Checking Docker daemon..."
if ! docker info >/dev/null 2>&1; then
  _fail "Docker daemon not running. Start Docker Desktop and retry."
  exit 2
fi
_pass "Docker daemon is running."

# ---------------------------------------------------------------------------
# Start the stack
# ---------------------------------------------------------------------------

_info "Starting docker compose stack (postgres + redis + api)..."
docker compose up -d postgres redis api

# ---------------------------------------------------------------------------
# Wait for postgres healthcheck (max 60s)
# ---------------------------------------------------------------------------

_info "Waiting for postgres to become healthy..."
if ! timeout 60 bash -c 'until docker compose ps postgres | grep -q "healthy"; do sleep 2; done'; then
  _fail "postgres did not become healthy within 60 seconds."
  exit 1
fi
_pass "postgres is healthy."

# ---------------------------------------------------------------------------
# Run alembic migrations
# ---------------------------------------------------------------------------

_info "Running alembic upgrade head..."
if ! docker compose exec -T api alembic upgrade head; then
  _fail "alembic upgrade head failed."
  exit 1
fi
_pass "alembic migrations applied."

# ---------------------------------------------------------------------------
# Seed one KAP company row via seed_companies.py
# ---------------------------------------------------------------------------

_info "Seeding company rows (seed_companies.py)..."
if ! docker compose exec -T api python scripts/seed_companies.py; then
  _fail "seed_companies.py failed."
  exit 1
fi
_pass "Company seed completed."

# ---------------------------------------------------------------------------
# Wait for API healthcheck (max 60s)
# ---------------------------------------------------------------------------

_info "Waiting for API to accept requests on port ${SMOKE_API_PORT}..."
if ! timeout 60 bash -c "until curl -sf ${HEALTH_URL} >/dev/null; do sleep 1; done"; then
  _fail "API did not respond at ${HEALTH_URL} within 60 seconds."
  exit 1
fi

# ---------------------------------------------------------------------------
# Check 1: GET /v1/health returns 200 with status field
# ---------------------------------------------------------------------------

_info "Checking ${HEALTH_URL} ..."
health_body="$(curl -sf --max-time 10 "${HEALTH_URL}")"
http_status="$(curl -so /dev/null -w "%{http_code}" --max-time 10 "${HEALTH_URL}")"

if [ "${http_status}" != "200" ]; then
  _fail "/v1/health returned HTTP ${http_status}, expected 200."
  exit 1
fi

if ! echo "${health_body}" | grep -q '"status"'; then
  _fail "/v1/health body missing 'status' field. Body: ${health_body}"
  exit 1
fi
_pass "GET /v1/health returned 200 with status field."

# ---------------------------------------------------------------------------
# Check 2 (optional): authenticated /v1/filings/latest and /v1/kap/notifications
# ---------------------------------------------------------------------------

if [ -n "${SMOKE_API_KEY}" ]; then
  _info "SMOKE_API_KEY set -- checking authenticated endpoints..."

  filings_status="$(curl -so /dev/null -w "%{http_code}" --max-time 10 \
    -H "Authorization: Bearer ${SMOKE_API_KEY}" \
    "${FILINGS_URL}")"

  if [ "${filings_status}" != "200" ]; then
    _fail "GET /v1/filings/latest returned HTTP ${filings_status}, expected 200."
    exit 1
  fi

  filings_body="$(curl -sf --max-time 10 \
    -H "Authorization: Bearer ${SMOKE_API_KEY}" \
    "${FILINGS_URL}")"

  if ! echo "${filings_body}" | grep -q '"data"'; then
    _fail "/v1/filings/latest body missing 'data' envelope. Body: ${filings_body}"
    exit 1
  fi
  _pass "GET /v1/filings/latest returned 200 with data envelope."

  kap_status="$(curl -so /dev/null -w "%{http_code}" --max-time 10 \
    -H "Authorization: Bearer ${SMOKE_API_KEY}" \
    "${KAP_URL}")"

  if [ "${kap_status}" != "200" ]; then
    _fail "GET /v1/kap/notifications returned HTTP ${kap_status}, expected 200."
    exit 1
  fi
  _pass "GET /v1/kap/notifications returned 200 (legacy compat check)."
else
  _info "SMOKE_API_KEY not set -- skipping /v1/filings/latest and /v1/kap/notifications checks."
  _info "To run full auth checks: SMOKE_API_KEY=bdt_live_... bash api/scripts/smoke.sh"
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

printf "\n${GREEN}Smoke test passed.${RESET}\n"
