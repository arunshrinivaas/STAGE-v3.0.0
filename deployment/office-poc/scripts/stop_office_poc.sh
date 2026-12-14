#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PID_DIR="${ROOT_DIR}/.pids"

for name in backend frontend; do
  PID_FILE="${PID_DIR}/${name}.pid"
  if [ -f "${PID_FILE}" ]; then
    PID="$(cat "${PID_FILE}")"
    if kill -0 "${PID}" 2>/dev/null; then
      kill "${PID}" && echo "Stopped ${name} (PID ${PID})."
    fi
    rm -f "${PID_FILE}"
  fi
done
