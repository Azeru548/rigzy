#!/bin/sh
# One Fly Machine runs both processes.
#
# A Fly volume can attach to exactly one Machine, and each `[processes]` entry gets its own
# Machine. The API and the scheduler therefore share this one container: the scheduler is a
# child process here, not a separate Fly process group.
#
# If the API exits the whole Machine exits, so Fly restarts it. If the scheduler exits (a missing
# key, a database error, a crash) it is restarted after a pause, and the API keeps serving the
# data already collected. One bad ingestion cycle must not take the read product down.
set -u

DB="${DB_PATH:-/data/rigzy.db}"
PORT="${PORT:-8000}"
BACKUPS="${BACKUP_DIR:-/data/backups}"

python -m backend.app --db "$DB" --host 0.0.0.0 --port "$PORT" &
api_pid=$!

(
  while true; do
    python -m backend.jobs.schedule --db "$DB" --backup-dir "$BACKUPS" --tick 60
    code=$?
    echo "scheduler exited with code $code; restarting in 60s" >&2
    sleep 60
  done
) &
sched_pid=$!

stop() {
  kill -TERM "$api_pid" "$sched_pid" 2>/dev/null || true
  wait 2>/dev/null || true
  exit 0
}
trap stop INT TERM

# `wait` on the API: when it exits, the container exits and Fly replaces the Machine.
wait "$api_pid"
code=$?
echo "api exited with code $code; stopping the scheduler" >&2
kill -TERM "$sched_pid" 2>/dev/null || true
wait 2>/dev/null || true
exit 1
