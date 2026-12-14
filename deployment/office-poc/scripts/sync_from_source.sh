#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${PKG_DIR}/../.." && pwd)"

echo "Synchronizing deployment/office-poc from ${REPO_ROOT}..."

rsync -a --delete \
  --exclude='.env' \
  --exclude='.env.*' \
  --include='.env.office.example' \
  --exclude='.venv' \
  --exclude='__pycache__' \
  --exclude='.pytest_cache' \
  --exclude='*.db' \
  --exclude='*.sqlite*' \
  --exclude='test_*.py' \
  --exclude='seed_office_demo.py' \
  "${REPO_ROOT}/backend/" "${PKG_DIR}/backend/"

rsync -a --delete \
  --exclude='.env*' \
  --include='.env.office.example' \
  --exclude='node_modules' \
  --exclude='.next*' \
  --exclude='e2e' \
  --exclude='tests' \
  --exclude='playwright-report' \
  --exclude='test-results' \
  --exclude='tsconfig.tsbuildinfo' \
  --exclude='next-env.d.ts' \
  "${REPO_ROOT}/frontend/" "${PKG_DIR}/frontend/"

cp "${REPO_ROOT}/docs/deployment/TASK-4.0-OFFICE-PORTABILITY-AUDIT.md" "${PKG_DIR}/docs/"
cp "${REPO_ROOT}/docs/deployment/OFFICE-DEPLOYMENT-RUNBOOK.md" "${PKG_DIR}/docs/"
chmod +x "${PKG_DIR}/scripts/"*.sh

echo "Sync complete."
