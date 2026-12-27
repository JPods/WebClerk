#!/bin/bash
# WebClerk launcher — starts backend (Django + Celery) and frontend (Vite)
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
BACKEND_DIR="$SCRIPT_DIR/backend"
FRONTEND_DIR="$SCRIPT_DIR/frontend"
# Logs live in the work folder, the sibling of data/ (backend/common/work_folders.json).
LOG_DIR="$(dirname "$SCRIPT_DIR")/work/logs"
mkdir -p "$LOG_DIR"
# The beat schedule lives in the work folder too. In /tmp the system cleared it under a running
# worker (2026-11-26: "disk I/O error"), and the worker ran no task for two and a half days.
BEAT_DIR="$(dirname "$SCRIPT_DIR")/work/celery"
mkdir -p "$BEAT_DIR"

# Several installations share a computer. This one's own processes run in its own backend folder, and
# only those are ever stopped here: never another installation's, nor another program on the port.
folder_of() {
  if [ -d /proc/self ]; then readlink "/proc/$1/cwd" 2>/dev/null || true
  else lsof -a -p "$1" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p'; fi
}

# own_of <pid>...: those of them that are this installation's.
own_of() {
  local pid
  for pid in "$@"; do
    if [ "$(folder_of "$pid")" = "$BACKEND_DIR" ]; then echo "$pid"; fi
  done
}

on_port_8000() { lsof -nP -tiTCP:8000 -sTCP:LISTEN 2>/dev/null || true; }
celery_workers() { pgrep -f "celery -A webclerk3_api" 2>/dev/null || true; }

stop_own() {
  local pid
  for pid in $(own_of $(on_port_8000) $(celery_workers)); do
    kill "$pid" 2>/dev/null || true
  done
}

# Track child PIDs for cleanup
PIDS=()

cleanup() {
  echo ""
  echo "Shutting down WebClerk..."
  for pid in "${PIDS[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
  stop_own
  wait 2>/dev/null
  echo "Stopped."
}

trap cleanup EXIT INT TERM

echo "========================================"
echo "  WebClerk"
echo "========================================"

# ── Preflight checks ─────────────────────────────────────────────

if [ ! -d "$BACKEND_DIR/venv" ]; then
  echo "ERROR: Backend not installed. Run ./install.sh first."
  exit 1
fi

if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
  echo "ERROR: Frontend not installed. Run ./install.sh first."
  exit 1
fi

if ! command -v lsof &>/dev/null; then
  echo "ERROR: lsof is required (it says which program holds port 8000). Install it with your package manager."
  exit 1
fi

# ── What this installation left running ──────────────────────────

# A worker finishes the job it is on before it stops. Two workers would each run every scheduled job,
# so nothing starts while one is left.
stop_own
STILL=""
for i in $(seq 1 60); do
  STILL="$(own_of $(on_port_8000) $(celery_workers))"
  if [ -z "$STILL" ]; then break; fi
  if [ "$i" -eq 5 ]; then echo "Waiting for this installation's own processes to finish and stop..."; fi
  sleep 1
done
if [ -n "$STILL" ]; then
  echo "ERROR: these processes of this installation have not stopped, so nothing was started:"
  for pid in $STILL; do
    echo "  process $pid: $(ps -o command= -p "$pid" 2>/dev/null)"
  done
  echo "They may be finishing a job. Run ./start.sh again shortly; to stop one at once: kill -9 <process>."
  exit 1
fi
HELD_BY="$(on_port_8000)"
if [ -n "$HELD_BY" ]; then
  echo "ERROR: port 8000 is in use, so WebClerk cannot start:"
  for pid in $HELD_BY; do
    echo "  process $pid, running in $(folder_of "$pid"): $(ps -o command= -p "$pid" 2>/dev/null)"
  done
  echo "Stop that program where it was started, then run ./start.sh again."
  exit 1
fi

# ── Start Ollama (if installed) ───────────────────────────────────

if command -v ollama &>/dev/null; then
  if curl -s http://localhost:11434/api/tags >/dev/null 2>&1; then
    echo "Ollama:    running"
  else
    ollama serve >> "$LOG_DIR/ollama.log" 2>&1 &
    PIDS+=($!)
    echo "Ollama:    started (log: ../work/logs/ollama.log)"
  fi
else
  echo "Ollama:    not installed (AI features disabled)"
fi

# ── Start Celery ──────────────────────────────────────────────────

cd "$BACKEND_DIR"
venv/bin/python -m celery -A webclerk3_api worker \
  -l info \
  --concurrency=2 \
  -P solo \
  --without-heartbeat \
  -B \
  -s "$BEAT_DIR/celerybeat-schedule" \
  >> "$LOG_DIR/celery.log" 2>&1 &
PIDS+=($!)
echo "Celery:    started (log: ../work/logs/celery.log)"

# ── Wait for PostgreSQL ───────────────────────────────────────────

echo -n "Postgres:  "
for i in $(seq 1 30); do
  if pg_isready -q 2>/dev/null; then
    echo "ready"
    break
  fi
  if [ "$i" -eq 30 ]; then
    echo "WARNING: not responding after 30s — starting Django anyway"
  fi
  sleep 1
done

# ── Start Django ──────────────────────────────────────────────────

cd "$BACKEND_DIR"
venv/bin/python manage.py runserver 2>&1 &
PIDS+=($!)
echo "Django:    http://localhost:8000"

# ── Start Vite ────────────────────────────────────────────────────

cd "$FRONTEND_DIR"
npm run dev 2>&1 &
PIDS+=($!)
echo "Vite:      http://localhost:5173"

echo ""
echo "  Press Ctrl+C to stop all services"
echo "========================================"

# Wait for any child to exit
wait
