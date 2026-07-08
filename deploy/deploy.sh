#!/usr/bin/env bash
#
# deploy/deploy.sh — copy this repo to the fog host "stellar" and bring the
# stack up there with the SAME docker-compose.yml used locally
# (docs/01_ARCHITECTURE.md §6, AI_BUILD_PROMPT.md "Deployment").
#
# Reads SSH user/host + password from stellar.md at the repo root (git-ignored
# — see .gitignore, README "Locked decisions"). This script:
#   - never prints stellar.md's contents,
#   - passes the password via the SSHPASS env var (not a CLI arg), so it does
#     not appear in `ps` output on the local machine,
#   - never copies stellar.md itself to the remote host.
#
# Usage:
#   ./deploy/deploy.sh
#   REMOTE_DIR=~/my-jute-stack ./deploy/deploy.sh   # override remote path

set -euo pipefail
set +x  # never trace this script — it briefly holds a password in $PASSWORD/$SSHPASS

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STELLAR_MD="$REPO_ROOT/stellar.md"
REMOTE_DIR="${REMOTE_DIR:-~/iot_v2}"

if [[ ! -f "$STELLAR_MD" ]]; then
  echo "stellar.md not found at repo root. Create it (git-ignored) with:" >&2
  echo "  cmd: ssh <user>@<host>" >&2
  echo "  passwd: <password>" >&2
  exit 1
fi

USER_HOST="$(grep -E '^cmd:' "$STELLAR_MD" | head -n1 | sed -E 's/^cmd:[[:space:]]*ssh[[:space:]]+//')"
PASSWORD="$(grep -E '^passwd:' "$STELLAR_MD" | head -n1 | sed -E 's/^passwd:[[:space:]]*//')"

if [[ -z "$USER_HOST" || -z "$PASSWORD" ]]; then
  echo "Could not parse 'cmd: ssh user@host' / 'passwd: ...' out of stellar.md — check its format." >&2
  echo "(Not printing its contents; fix the file and re-run.)" >&2
  exit 1
fi

if ! command -v sshpass >/dev/null 2>&1; then
  echo "sshpass is required for stellar.md's password-based auth." >&2
  echo "Install it, e.g.: sudo apt-get install sshpass   (Debian/Ubuntu)" >&2
  echo "               or: brew install hudochenkov/sshpass/sshpass  (macOS)" >&2
  echo "For anything beyond a demo, prefer switching stellar to SSH-key auth instead." >&2
  exit 1
fi

export SSHPASS="$PASSWORD"
unset PASSWORD

echo "==> Ensuring $REMOTE_DIR exists on stellar"
sshpass -e ssh -o StrictHostKeyChecking=accept-new "$USER_HOST" "mkdir -p $REMOTE_DIR"

echo "==> Syncing repo to stellar:$REMOTE_DIR (excluding .git, stellar.md, local data/model artifacts)"
sshpass -e rsync -az --delete \
  --exclude='.git' \
  --exclude='stellar.md' \
  --exclude='data/' \
  --exclude='__pycache__/' \
  --exclude='*.pyc' \
  --exclude='.venv/' \
  -e "sshpass -e ssh -o StrictHostKeyChecking=accept-new" \
  "$REPO_ROOT/" "$USER_HOST:$REMOTE_DIR/"

echo "==> Building and starting the stack on stellar (docker compose up -d --build)"
sshpass -e ssh -o StrictHostKeyChecking=accept-new "$USER_HOST" \
  "cd $REMOTE_DIR && docker compose up -d --build"

unset SSHPASS

echo "==> Done."
echo "Dashboards are loopback-bound on stellar (docs/01_ARCHITECTURE.md §6). Reach them via an SSH"
echo "tunnel over the tailnet, e.g.:"
echo "    ssh -L 8501:localhost:8501 -L 8502:localhost:8502 $USER_HOST"
echo "then open http://localhost:8501 (recorder) and http://localhost:8502 (prediction) locally."
