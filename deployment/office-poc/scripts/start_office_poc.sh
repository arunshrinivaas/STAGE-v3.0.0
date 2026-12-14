#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PID_DIR="${ROOT_DIR}/.pids"
mkdir -p "${PID_DIR}"

if [ ! -f "${ROOT_DIR}/backend/.env" ]; then
  echo "ERROR: ${ROOT_DIR}/backend/.env not found. Copy .env.office.example to .env and set DATABASE_URL." >&2
  exit 1
fi

set -a
source "${ROOT_DIR}/backend/.env"
set +a

BACKEND_PORT="${BACKEND_PORT:-8001}"
FRONTEND_PORT="${FRONTEND_PORT:-3001}"

if [ -z "${DATABASE_URL:-}" ] || [[ "${DATABASE_URL}" == *"<pg_user>"* ]]; then
  echo "ERROR: Set a valid PostgreSQL DATABASE_URL in ${ROOT_DIR}/backend/.env before starting." >&2
  exit 1
fi

DB_NAME="${DATABASE_URL##*/}"
DB_NAME="${DB_NAME%%\?*}"
if [ "${ALLOW_PROTECTED_DB:-0}" != "1" ]; then
  case "${DB_NAME}" in
    stage_v3|stage_v3_mig_test|stage_v3_ops_demo)
      echo "ERROR: Refusing to start against protected development/demo database '${DB_NAME}'. Use an isolated database (e.g., stage_v3_office_demo)." >&2
      exit 1
      ;;
  esac
fi

for name in backend frontend; do
  PID_FILE="${PID_DIR}/${name}.pid"
  if [ -f "${PID_FILE}" ]; then
    OLD_PID="$(cat "${PID_FILE}")"
    if kill -0 "${OLD_PID}" 2>/dev/null; then
      echo "ERROR: ${name} is already running (PID ${OLD_PID}). Stop it first with stop_office_poc.sh." >&2
      exit 1
    fi
    rm -f "${PID_FILE}"
  fi
done

for port in "${BACKEND_PORT}" "${FRONTEND_PORT}"; do
  if lsof -iTCP:"${port}" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
    echo "ERROR: Port ${port} is already in use. Stop the existing listener or override BACKEND_PORT/FRONTEND_PORT." >&2
    exit 1
  fi
done

echo "Starting STAGE Office POC Backend on 127.0.0.1:${BACKEND_PORT} (DB: ${DB_NAME})..."
(
  cd "${ROOT_DIR}/backend"
  exec nohup .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "${BACKEND_PORT}" < /dev/null
) > "${PID_DIR}/backend.log" 2>&1 &
echo $! > "${PID_DIR}/backend.pid"

echo "Starting STAGE Office POC Frontend on 127.0.0.1:${FRONTEND_PORT}..."
(
  cd "${ROOT_DIR}/frontend"
  export NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://127.0.0.1:${BACKEND_PORT}}"
  export NEXT_DIST_DIR="${NEXT_DIST_DIR:-.next_office}"
  if [ -d "${NEXT_DIST_DIR}" ]; then
    exec nohup ./node_modules/.bin/next start -H 127.0.0.1 -p "${FRONTEND_PORT}" < /dev/null
  else
    exec nohup ./node_modules/.bin/next dev -H 127.0.0.1 -p "${FRONTEND_PORT}" < /dev/null
  fi
) > "${PID_DIR}/frontend.log" 2>&1 &
echo $! > "${PID_DIR}/frontend.pid"

echo "Started. Backend PID $(cat "${PID_DIR}/backend.pid"), Frontend PID $(cat "${PID_DIR}/frontend.pid")."
echo "Open http://127.0.0.1:${FRONTEND_PORT}/dashboard/operations"
