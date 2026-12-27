"""Which database this server runs on, and so whose outside services it may use.

A restored copy of a database holds every Connection of the original, its addresses and its logins
included. Run as it was, a copy told live Alice about invoices that did not exist, and could have
sent real email (found 2026-12-20). So a database has an identity, and everything that reaches
outside it asks here whether it is the one that owns the way out:

  - a Connection names its owner (Connection.owned_by); connections.require_own compares it
  - a message on the Allie bus names its sender; Alice's inbox reads its own
  - Redis (celery's queue and results, the cache, the request counter) is keyed by it

The identity is this installation's WC_INSTANCE_UUID and the database's name: both are needed. The
name alone tells a rehearsal copy from the original on one machine, but two hosted servers may each
call theirs commerce_expert. The installation's id alone does not tell two databases of one
installation apart. The id lives in .env, so it does not travel in a dump.

No Django at import: settings.py reads this file.
"""
from __future__ import annotations

from pathlib import Path


class NoIdentity(Exception):
    """This installation has no WC_INSTANCE_UUID, so its database cannot be told from a copy."""


def join(installation: str, database: str) -> str:
    return f'{installation}/{database}'


def name() -> str:
    """The database this process is connected to (a test run's own, under pytest)."""
    from django.db import connections
    return connections['default'].settings_dict['NAME']


def identity() -> str:
    from django.conf import settings
    if not settings.WC_INSTANCE_UUID:
        raise NoIdentity('WC_INSTANCE_UUID is not set in .env: run manage.py init_instance_env, then restart')
    return join(settings.WC_INSTANCE_UUID, name())


def redis_name(installation: str, database: str) -> str:
    """This database's name in a Redis that other databases and programs share."""
    return f'wc:{database}:{installation[:8]}' if installation else f'wc:{database}'


#: Where a server keeps its files. A copy that does not name its own writes in the original's.
OWN_FOLDERS = ('DATA_DIR', 'WORK_DIR')


def refuse_borrowed_folders(env_file: Path, database: str, environ) -> None:
    """Stop a server whose database is not the one its .env names, until it names its own folders.

    The folders must come from the process's environment: what .env says, or leaves to the default,
    belongs to the database .env names."""
    from decouple import RepositoryEnv
    if not env_file.exists():
        return
    named = RepositoryEnv(str(env_file)).data.get('LOCAL_DATABASE_NAME') or ''
    missing = [key for key in OWN_FOLDERS if not environ.get(key)]
    if named and database != named and missing:
        raise RuntimeError(
            f"This server's database is {database}, but .env is for {named}. It would write its files in "
            f"{named}'s folders. Set {' and '.join(missing)} in the environment to folders of its own, "
            f"then start it again.")


def connection_age(argv) -> int:
    """Seconds a database connection is kept open between requests (Django's CONN_MAX_AGE).

    The development server (manage.py runserver) starts a thread for every connection a browser
    or the Vite proxy opens and keeps it for as long as that connection is kept alive; each thread
    has a database connection of its own. Kept open between requests, those are looked at again
    only when their thread serves another request, so a page that loads fifty pictures at once
    left fifty idle connections behind, and the next page found Postgres full and answered 500
    (browser pass 2026-12-26, defect 10). Under runserver a connection is closed when its request
    ends. A production server has a fixed number of workers, and each keeps its one connection.
    """
    return 0 if 'runserver' in list(argv)[1:] else 600
