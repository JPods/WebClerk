"""A shell command that repairs business records reads only on a bare run. It writes with --apply, and
--apply names the backup taken first (Q569, "an explicit apply flag and a named backup"; Bill: yes).

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)      # refuses --apply without a good backup
        ...
        if not apply:
            named_backup.say_how(self)

The one check of its kind (Q796: every --apply command that changes business records). A command that changes
settings, layouts or access lists logs what it changed instead (command_log).

The file is read, never loaded: pg_restore lists what it holds, then reads it to its end. It must be a whole
dump, of this database, with every table this database has, made in the last day.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
from calendar import timegm
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError

MAX_AGE_HOURS = 24
#: Two clocks may differ by this much before a file counts as dated in the future.
CLOCKS_DIFFER = 300
#: How a pg_dump file in the custom format (-Fc) begins. A plain SQL dump names no database and cannot be
#: checked without loading it, so it is not taken.
CUSTOM = b'PGDMP'
#: Reading a whole dump takes as long as its size; one that hangs is no backup.
READ_SECONDS = 3600


def add_arguments(parser) -> None:
    parser.add_argument('--apply', action='store_true', help='Write the changes. Without it, only report them.')
    parser.add_argument('--backup', metavar='FILE',
                        help=f'The pg_dump of this database made in the last {MAX_AGE_HOURS} hours. '
                             f'Required with --apply, which prints the command that makes one.')


def pg_dump_args(path) -> list[str]:
    """pg_dump of this server's own database to ``path``. The password is never in it. Run it with TZ=UTC: a
    dump keeps the time it was made without its zone, and why_not reads it as UTC."""
    from django.db import connection
    db = connection.settings_dict
    args = ['pg_dump', '-Fc', db['NAME'], '-f', str(path)]
    for flag, key in (('-h', 'HOST'), ('-p', 'PORT'), ('-U', 'USER')):
        value = str(db.get(key) or '')
        if value and not (key == 'HOST' and value == 'localhost'):
            args += [flag, value]
    return args


def backup_command() -> str:
    """The line an operator copies: it makes the folder and a dump only this account can read."""
    from django.db import connection
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    folder = Path(settings.DATA_DIR) / 'backups' / 'before-apply'
    path = folder / f"{connection.settings_dict['NAME']}-{stamp}.dump"
    return f'(umask 077 && mkdir -p {shlex.quote(str(folder))} && TZ=UTC {shlex.join(pg_dump_args(path))})'


def why_not(path) -> str:
    """What is wrong with the backup named; '' when it will do."""
    if not path:
        return '--apply needs --backup <file>, the backup taken first.'
    file = Path(path)
    if not file.is_file():
        return f'There is no backup file at {path}.'
    try:
        with file.open('rb') as f:
            head = f.read(len(CUSTOM))
    except OSError as e:
        return f'The backup {path} cannot be read: {e.strerror}.'
    if head != CUSTOM:
        return f'{path} is not a pg_dump file in the custom format (-Fc).'
    why = _date_is_wrong(path, file.stat().st_mtime)            # the cheap question first
    if why:
        return why
    listed, why = _pg_restore('--list', str(file))
    if why:
        return f'The backup {path} cannot be read: {why}'
    return (_date_is_wrong(path, _made_at(listed)) or _not_this_database(path, listed)
            or _not_whole(path, _pg_restore('--file', os.devnull, str(file))[1]))


def _pg_restore(*args) -> tuple:
    """(what it printed, what went wrong). It is given no database, so it can only read the file."""
    try:
        done = subprocess.run(['pg_restore', *args], capture_output=True, text=True, errors='replace',
                              timeout=READ_SECONDS, env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'})
    except FileNotFoundError:
        return '', 'pg_restore is not installed here, and a backup is checked with it.'
    except subprocess.TimeoutExpired:
        return '', f'pg_restore did not finish in {READ_SECONDS} seconds.'
    said = (done.stderr.strip().splitlines() or [f'pg_restore ended with {done.returncode}.'])[0]
    return done.stdout, said if done.returncode else ''


def _made_at(listed: str):
    """When the dump says it was made; None when it does not say. The file's own date is not enough: a copy
    of an old dump is a new file."""
    said = re.search(r'^;\s*Archive created at (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)', listed, re.M)
    return timegm(time.strptime(said.group(1), '%Y-%m-%d %H:%M:%S')) if said else None


def _date_is_wrong(path, made) -> str:
    if made is None:
        return f'The backup {path} does not say when it was made.'
    age = time.time() - made
    if age < -CLOCKS_DIFFER:
        return (f'The backup {path} is dated in the future. A dump made by hand carries the local time: make it '
                f'with TZ=UTC, as the command above does.')
    if age > MAX_AGE_HOURS * 3600:
        return f'The backup {path} is more than {MAX_AGE_HOURS} hours old.'
    return ''


def _not_this_database(path, listed: str) -> str:
    """The dump's own list: the name of the database it was made from, and the rows of every table here."""
    from django.db import connection
    here = connection.settings_dict['NAME']
    said = re.search(r'^;\s*dbname: (.*)$', listed, re.M)
    name = said.group(1).strip() if said else ''
    if name != here:
        return f'The backup {path} is of the database {name or "(not named)"}, and this one is {here}.'
    held = set(re.findall(r'^\d+; \d+ \d+ TABLE DATA \S+ (\S+) ', listed, re.M))
    lacks = sorted(set(connection.introspection.table_names()) - held)
    if lacks:
        return (f'The backup {path} does not hold the rows of {len(lacks)} table(s) of this database: '
                f'{", ".join(lacks[:5])}.')
    return ''


def _not_whole(path, why: str) -> str:
    return f'The backup {path} is not whole: {why}' if why else ''


def asked_to_apply(command, options) -> bool:
    """False on a bare run. With --apply: prints the backup command, then refuses unless --backup names a
    whole dump of this database made in the last day. Asked before the command reads or writes a record."""
    if not options['apply']:
        return False
    command.stdout.write('Back up first, with this command:')
    command.stdout.write(f'  {backup_command()}')
    problem = why_not(options.get('backup'))
    if problem:
        raise CommandError(f'Nothing was changed. {problem} Make one with the command above, then run again with '
                           f'--apply --backup <that file>.')
    command.stdout.write(f"Backup named: {options['backup']}")
    return True


def say_how(command) -> None:
    """The last line of a bare run."""
    command.stdout.write('Nothing was written. To write: back up, then run again with --apply --backup <file>.')
