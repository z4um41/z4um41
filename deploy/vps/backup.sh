#!/usr/bin/env bash
# Nightly backup for a single-host ZAUM VPS deployment.
#
# Backs up:
#   - PostgreSQL databases (zaum + synapse) via pg_dump
#   - 3d witness chain (.zaum-data/witness)
#   - Credentials & Synapse signing keys (.zaum-data/credentials, .zaum-data/synapse/*.signing.key)
#   - Face memory (.zaum-data/face_memory)
#
# Stores local snapshots in BACKUP_DIR (retains last 14) and, if RESTIC_REPOSITORY
# and RESTIC_PASSWORD are set, pushes an encrypted off-box snapshot to S3 / R2 / B2.
set -euo pipefail

REPO_DIR="${ZAUM_REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
DATA_DIR="${ZAUM_DATA_DIR:-${REPO_DIR}/.zaum-data}"
BACKUP_DIR="${ZAUM_BACKUP_DIR:-/var/backups/zaum}"
KEEP_LOCAL="${ZAUM_BACKUP_KEEP_LOCAL:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
STAGE_DIR="${BACKUP_DIR}/zaum-${STAMP}"

if [[ -f "${REPO_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_DIR}/.env"
  set +a
fi

mkdir -p "${STAGE_DIR}"
chmod 700 "${BACKUP_DIR}" "${STAGE_DIR}"

echo "==> [${STAMP}] Dumping PostgreSQL databases (zaum, synapse)..."
docker compose -f "${REPO_DIR}/compose.yaml" -f "${REPO_DIR}/deploy/vps/compose.prod.yaml" \
  exec -T postgres pg_dump -U postgres -Fc zaum > "${STAGE_DIR}/zaum.pgdump"
docker compose -f "${REPO_DIR}/compose.yaml" -f "${REPO_DIR}/deploy/vps/compose.prod.yaml" \
  exec -T postgres pg_dump -U postgres -Fc synapse > "${STAGE_DIR}/synapse.pgdump"

echo "==> [${STAMP}] Archiving 3d witness chain, credentials, and face memory..."
tar -czf "${STAGE_DIR}/zaum-data.tar.gz" -C "${DATA_DIR}" \
  --ignore-failed-read \
  witness credentials face_memory synapse/homeserver.yaml synapse/appservice-zaum.yaml \
  2>/dev/null || true

# Also capture Synapse signing key(s) if present
if compgen -G "${DATA_DIR}/synapse/*.signing.key" >/dev/null 2>&1; then
  tar -czf "${STAGE_DIR}/synapse-keys.tar.gz" -C "${DATA_DIR}/synapse" ./*.signing.key
fi

chmod -R 600 "${STAGE_DIR}"/*

if [[ -n "${RESTIC_REPOSITORY:-}" && -n "${RESTIC_PASSWORD:-}" ]]; then
  echo "==> [${STAMP}] Pushing encrypted snapshot to ${RESTIC_REPOSITORY}..."
  restic snapshots >/dev/null 2>&1 || restic init
  restic backup "${STAGE_DIR}" --tag zaum
  restic forget --keep-daily 14 --keep-weekly 8 --keep-monthly 6 --prune
fi

echo "==> [${STAMP}] Pruning local snapshots beyond last ${KEEP_LOCAL}..."
find "${BACKUP_DIR}" -maxdepth 1 -mindepth 1 -type d -name 'zaum-*' | sort -r | tail -n "+$((KEEP_LOCAL + 1))" | xargs -r rm -rf

echo "==> [${STAMP}] Backup complete: ${STAGE_DIR}"
