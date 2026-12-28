# WebClerk

Open source, free, bottom-up commerce platform.

**License:** Apache 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE)

## Prerequisites

| Tool | Version | Install |
|------|---------|---------|
| Python | 3.13+ | `brew install python@3.13` |
| Node.js | 20+ | `brew install node` |
| PostgreSQL | 16+ | `brew install postgresql@16 && brew services start postgresql@16` |
| Redis | 7+ | `brew install redis && brew services start redis` |
| Ollama | latest | `brew install ollama` (optional — enables AI features) |

## Quick Start

```bash
git clone https://github.com/JPods/WebClerk.git
cd WebClerk
./install.sh
./start.sh
```

The installer creates virtual environments, installs dependencies, sets up the database, and writes `.env` files. The launcher starts both backend and frontend.

## Manual Setup

If you prefer to set things up yourself:

### Backend

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Create database
createdb commerce_expert

# Configure environment
cp .env.template .env
python3 -I common/signing_key.py .env    # makes this installation's signing key; it does not start without one
# Edit .env — set LOCAL_DATABASE_USER to your postgres user.
# To try it on your own computer: DATA_SET_KIND=demo, DEBUG=True and TRUSTED_PROXY_HOPS=0 (no nginx in front)
# For a real company: PORTAL_URL, the https address people open it at

# Initialize
python manage.py init_instance_env
python manage.py connection_keys make    # the key that encrypts the keys kept on Connections; back it up
python manage.py migrate
python manage.py add_owner --email you@example.com --first Your --last Name    # the owner (a superuser); asks for the password twice, or add --link to print a one-time link instead
python manage.py runserver
```

Backend runs at http://localhost:8000

### Frontend

```bash
cd frontend
npm install

# Configure environment
cp .env-example .env

npm run dev
```

Frontend runs at http://localhost:5173

## Environment Files

Both `.env` files are gitignored. The installer creates them from templates. Key settings:

**Backend** (`backend/.env`):
- `DB_MODE` — `local` (default) or `remote`
- `LOCAL_DATABASE_NAME` — default `commerce_expert`
- `SECRET_KEY` — signs every login; made by the installer, never shared or copied
- `CONNECTION_KEYS_KEY` — encrypts the keys kept on Connections; made by the installer. Keep a copy apart from the database backups
- `DATA_SET_KIND` — `live` for a real company; `demo`, `training` or `dev` otherwise. The screens show it too, and their build stops without it: rebuild them after changing it
- `DEBUG` — `True` only where `DATA_SET_KIND` is not `live`; the server refuses to start otherwise
- `PORTAL_URL` — the one https address people open it at, on your own domain. The server answers to that host name and no other, and does not start without it unless `DEBUG=True`

**Frontend** (`frontend/.env`):
- `VITE_API_URL` — backend URL (default `http://localhost:8000`)
- `VITE_ENV` — `DEV` or `PROD`

## Backup and Restore

A restore needs two things, kept in two places:

1. The backup of the database.
2. `CONNECTION_KEYS_KEY` from `backend/.env`. It opens the keys the company entered on its Connections: carriers, card payments, the mail login, partners' sync keys. They are encrypted in the database, so a backup of it alone does not show them.

If that key is lost, those entered keys are lost with it, and nothing else is: run `python manage.py connection_keys clear --id <id>` for each Connection the server names at start, then `make`, restart, and enter the keys again. `make` replaces a key that is missing or damaged, and leaves a sound one.

`python manage.py connection_keys check` says whether every kept key opens. To change the key, see `python manage.py connection_keys --help`.

### Upgrading an installation that already has Connections

Do these in order, once for each installation (each has its own `.env` and its own key):

1. Back up the database.
2. Stop the server and the Celery worker, and put the new code in place.
3. `python manage.py connection_keys make` writes the key to `backend/.env`.
4. Copy `CONNECTION_KEYS_KEY` to a safe place, apart from the database backups.
5. `python manage.py migrate` encrypts the keys. If it stops, it changed nothing and names each Connection to correct. Something that may or may not be a key is settled with `connection_keys settle`, as the message says; then run it again.
6. `python manage.py connection_keys check`, then start the server and the worker.

Backups made before step 5 hold those keys as readable text. Keep them as carefully as the keys, or delete them when you no longer need them.

## Project Structure

```
WebClerk/
  LICENSE              Apache 2.0
  NOTICE               Dependency attribution
  install.sh           One-time setup
  start.sh             Launch backend + frontend
  backend/             Django REST API
    apps/              Django applications
    requirements.txt   Python dependencies
    manage.py          Django management
    runserver.sh       Backend launcher (with Celery, Ollama)
  frontend/            React + TypeScript + Vite
    src/               Application source
    package.json       Node dependencies
```

## Development

After initial setup, daily workflow is:

```bash
cd WebClerk
./start.sh
```

This starts:
- Django on port 8000 (with auto-restart on code changes)
- Celery worker + beat (background tasks)
- Ollama (if installed — AI features)
- Vite dev server on port 5173 (with hot reload)

Press `Ctrl+C` to stop everything.

## Copyright

Copyright 2024-2026 JPods LLC
