#!/usr/bin/env bash
#
# Off-site backup of the home stack to a restic repository (GCS backend).
#
#   1. Snapshots each app's SQLite DB *consistently* (online-backup API) and
#      runs PRAGMA integrity_check — a corrupt DB ABORTS the run rather than
#      shipping a bad snapshot over a good one.
#   2. Backs up the DB snapshots + app config (.env) + calendar attachments +
#      books + music into one restic snapshot.
#   3. Applies the keep-daily/weekly/monthly retention policy and prunes.
#
# Meant to run as root via restic-backup.service, which loads the repository
# and GCS credentials from /etc/restic/home-stack.env. See docs/OPERATIONS.md.
#
# restic finds the repo + auth in the environment:
#   RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE,
#   GOOGLE_PROJECT_ID, GOOGLE_APPLICATION_CREDENTIALS
#
set -euo pipefail

# --- config (override via the systemd EnvironmentFile) -----------------------
# Stack root = the parent of the dashboard repo (where library/, calendar/,
# tapes/ and dashboard/ sit side by side), derived from this script's location.
STACK_ROOT="${STACK_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"

# Where the bulk media lives is the stack's own setting — the FOLDER_BOOKS /
# FOLDER_MUSIC lines of the dashboard's .env (docs/APPS.md) — read by the same
# script that renders the Deploy tab's mounts.
BOOK_DIR="$(python3 "$STACK_ROOT/dashboard/scripts/stack_render.py" folder books)"
MUSIC_DIR="$(python3 "$STACK_ROOT/dashboard/scripts/stack_render.py" folder music)"

# Stable staging dir for the consistent DB snapshots (kept off the repo tree).
STAGING="${BACKUP_STAGING_DIR:-/var/lib/home-stack-backup}"

# Retention.
KEEP_DAILY="${KEEP_DAILY:-7}"
KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
KEEP_MONTHLY="${KEEP_MONTHLY:-6}"

# Tag applied to every snapshot this script makes; retention is scoped to it so
# we never forget snapshots made by other restic jobs sharing the repo.
TAG="${RESTIC_TAG:-home-stack}"

log() { printf '%s  %s\n' "$(date -u +%FT%TZ)" "$*"; }
die() { LAST_ERR="$*"; log "ERROR $*"; exit 1; }

command -v restic  >/dev/null 2>&1 || die "restic not found on PATH"
command -v sqlite3 >/dev/null 2>&1 || die "sqlite3 not found on PATH"
[[ -n "${RESTIC_REPOSITORY:-}" ]] || die "RESTIC_REPOSITORY is not set (load /etc/restic/home-stack.env)"

# --- run-status file (consumed by the dashboard "Backups" card) -------------
# Written on EVERY exit, success or failure, so a silently-failing backup is
# still visible. The dashboard mounts this file read-only — never the repo
# password or GCS key, which stay in /etc/restic on the host only.
STATUS_FILE="${BACKUP_STATUS_FILE:-/var/lib/home-stack-backup-status/status.json}"
STARTED="$(date -u +%FT%TZ)"
START_EPOCH="$(date +%s)"
STAGE="starting"
DB_RESULTS=""
SNAPSHOT_COUNT=null
REPO_BYTES=null
LAST_ERR=""

write_status() {
  local rc=$? ok=false finished err
  [[ $rc -eq 0 ]] && ok=true
  finished="$(date -u +%FT%TZ)"
  if [[ $rc -eq 0 ]]; then err=null; else err="\"${LAST_ERR:-failed during: $STAGE}\""; fi
  mkdir -p "$(dirname "$STATUS_FILE")"
  cat > "$STATUS_FILE" <<JSON
{
  "ok": $ok,
  "exit_code": $rc,
  "stage": "$STAGE",
  "started_at": "$STARTED",
  "finished_at": "$finished",
  "duration_seconds": $(( $(date +%s) - START_EPOCH )),
  "databases": [$DB_RESULTS],
  "snapshot_count": $SNAPSHOT_COUNT,
  "repo_bytes": $REPO_BYTES,
  "error": $err
}
JSON
  chmod 644 "$STATUS_FILE" 2>/dev/null || true
}

DB_STAGE="$STAGING/db"
rm -rf "$DB_STAGE"
mkdir -p "$DB_STAGE"
trap 'write_status; rm -rf "$DB_STAGE"' EXIT

# While a run is going the file says so, keeping the last run's results, and
# the write on exit replaces it. One still marked running hours later was cut
# off (a power cut, or the process killed) before it could write.
python3 - "$STATUS_FILE" "$STARTED" <<'EOF' || true
import json, os, sys
path, started = sys.argv[1:]
try:
    data = json.load(open(path))
except (OSError, ValueError):
    data = {}
data["running_since"] = started
os.makedirs(os.path.dirname(path), exist_ok=True)
json.dump(data, open(path, "w"), indent=2)
os.chmod(path, 0o644)
EOF

# --- 1. where the stack keeps its data ---------------------------------------
# By convention (docs/APPS.md): each app keeps its data in <repo>/instance/,
# ignored by git; the dashboard in data/. Every such folder is backed up, so a
# new app is covered without touching this script. A folder that git tracks
# (situation's data/, which is code) isn't data and is left out. The backup runs
# as root and the repos are the user's, which git refuses to read unless told
# the repo is safe: told here, for this one command, not in root's git config.
DATA_DIRS=()
for dir in "$STACK_ROOT"/*/; do
  dir="${dir%/}"
  [[ -d "$dir/.git" ]] || continue
  for sub in instance data; do
    [[ -d "$dir/$sub" ]] && git -c safe.directory="$dir" -C "$dir" check-ignore -q "$sub/.backup-probe" && DATA_DIRS+=( "$dir/$sub" )
  done
done
(( ${#DATA_DIRS[@]} )) || die "no app data folders found under $STACK_ROOT"

# --- 2. consistent SQLite snapshots -----------------------------------------
# Every database in those folders, copied with the online-backup API (safe while
# the apps run) and checked; the live files themselves are excluded below. Named
# after the app ("calendar.db"), or app-and-path when it has more than one or it
# sits in a subfolder, without repeats ("dashboard-mcp.db").
STAGE="snapshotting databases"
for data in "${DATA_DIRS[@]}"; do
  app="$(basename "$(dirname "$data")")"
  mapfile -t dbs < <(find "$data" -name '*.db' -type f -not -path '*/cache/*' | sort)
  top=0
  for db in "${dbs[@]}"; do [[ "$(dirname "$db")" == "$data" ]] && top=$((top + 1)); done
  for db in "${dbs[@]}"; do
    rel="${db#"$data"/}"
    full="$app/${rel%.db}"
    if [[ "$rel" != */* && $top -eq 1 ]]; then name="$app"; else name="$(tr / '\n' <<<"$full" | uniq | paste -sd- -)"; fi
    [[ -e "$DB_STAGE/$name.db" ]] && name="${full//\//-}"
    dst="$DB_STAGE/$name.db"
    log "snapshot $name ($db) -> $dst"
    # .timeout lets the online backup wait out a writer instead of failing.
    sqlite3 "$db" -cmd ".timeout 10000" ".backup '$dst'"
    result="$(sqlite3 "$dst" 'PRAGMA integrity_check;')"
    if [[ "$result" == "ok" ]]; then
      DB_RESULTS="${DB_RESULTS:+$DB_RESULTS,}{\"app\":\"$name\",\"ok\":true}"
    else
      DB_RESULTS="${DB_RESULTS:+$DB_RESULTS,}{\"app\":\"$name\",\"ok\":false}"
      die "$name snapshot failed integrity_check: $result"
    fi
  done
done

# --- 3. assemble backup paths -----------------------------------------------
PATHS=( "$DB_STAGE" "${DATA_DIRS[@]}" )

# Each app's config (.env holds secrets; restic encrypts the repo at rest).
for data in "${DATA_DIRS[@]}"; do
  [[ -f "$(dirname "$data")/.env" ]] && PATHS+=( "$(dirname "$data")/.env" )
done

# The phone apps' signing keys (restic encrypts them): lose one and phones
# refuse every update to that app, so it can only be reinstalled from scratch.
KEYS_DIR="${SIGNING_KEYS_DIR:-$STACK_ROOT/../keys}"
[[ -d "$KEYS_DIR" ]] && PATHS+=( "$KEYS_DIR" )

# Bulk media.
[[ -d "$BOOK_DIR"  ]] && PATHS+=( "$BOOK_DIR" )  || log "WARN  books dir ${BOOK_DIR:-unset} missing — skipping"
[[ -d "$MUSIC_DIR" ]] && PATHS+=( "$MUSIC_DIR" ) || log "WARN  music dir ${MUSIC_DIR:-unset} missing — skipping"

# --- 4. back up --------------------------------------------------------------
STAGE="backing up"
log "backing up ${#PATHS[@]} path(s) to $RESTIC_REPOSITORY"
restic backup \
  --tag "$TAG" \
  --exclude-caches \
  --exclude='covers' \
  --exclude='cache' \
  --exclude='thumbs' \
  --exclude='phone-apps' \
  --exclude='_downloads' \
  --exclude="$STACK_ROOT/*/*/**/*.db" \
  --exclude="$STACK_ROOT/*/*/**/*.db-wal" \
  --exclude="$STACK_ROOT/*/*/**/*.db-shm" \
  --exclude="$STACK_ROOT/*/*/**/*.db-journal" \
  --exclude='*.bak' \
  --exclude='*.corrupt-*' \
  --exclude='*.pre-*.bak' \
  --exclude='__pycache__' \
  --exclude='.git' \
  --exclude='.venv' \
  --exclude='node_modules' \
  "${PATHS[@]}"

# --- 5. retention ------------------------------------------------------------
STAGE="pruning"
# Pruning needs the repo to itself. A restic run that was killed (say a
# restore drill stopped with pkill) leaves its lock behind and would block
# every prune after it; `unlock` clears only stale locks (dead process or
# old), never a live one, so a run in progress is safe.
restic unlock
log "applying retention (daily=$KEEP_DAILY weekly=$KEEP_WEEKLY monthly=$KEEP_MONTHLY)"
restic forget \
  --tag "$TAG" \
  --keep-daily "$KEEP_DAILY" \
  --keep-weekly "$KEEP_WEEKLY" \
  --keep-monthly "$KEEP_MONTHLY" \
  --prune

# --- 5b. repo stats for the status card (best-effort; never fails the run) ---
STAGE="collecting stats"
_stats="$(restic stats --mode raw-data --json 2>/dev/null || true)"
REPO_BYTES="$(printf '%s' "$_stats" | grep -oE '"total_size":[0-9]+' | grep -oE '[0-9]+' || true)"
SNAPSHOT_COUNT="$(printf '%s' "$_stats" | grep -oE '"snapshots_count":[0-9]+' | grep -oE '[0-9]+' || true)"
[[ "$REPO_BYTES"     =~ ^[0-9]+$ ]] || REPO_BYTES=null
[[ "$SNAPSHOT_COUNT" =~ ^[0-9]+$ ]] || SNAPSHOT_COUNT=null

# --- 6. optional structural check (RUN_CHECK=1) ------------------------------
if [[ "${RUN_CHECK:-0}" == "1" ]]; then
  STAGE="checking"
  log "running restic check"
  restic check
fi

STAGE="done"
log "backup complete"
