"""A shell command that repairs business records reads only on a bare run. It writes with --apply, and
--apply names the backup taken first (Q569, "an explicit apply flag and a named backup"; Bill: yes).

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)      # refuses --apply without a good backup
        ...
        if not apply:
            named_backup.say_how(self)

The one check of its kind. A command whose whole work is sample or demo records asks
data_set.require_disposable instead.
"""
from __future__ import annotations

import shlex
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError

MAX_AGE_HOURS = 24
#: How a pg_dump file begins: the custom format (-Fc), and plain SQL within its first lines.
CUSTOM, PLAIN = b'PGDMP', b'PostgreSQL database dump'


def add_arguments(parser) -> None:
    parser.add_argument('--apply', action='store_true', help='Write the changes. Without it, only report them.')
    parser.add_argument('--backup', metavar='FILE',
                        help=f'The pg_dump of this database made in the last {MAX_AGE_HOURS} hours. '
                             f'Required with --apply, which prints the command that makes one.')


def pg_dump_args(path) -> list[str]:
    """pg_dump of this server's own database to ``path``. The password is never in it."""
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
    return f'(umask 077 && mkdir -p {shlex.quote(str(folder))} && {shlex.join(pg_dump_args(path))})'


def why_not(path) -> str:
    """What is wrong with the backup named; '' when it will do."""
    if not path:
        return '--apply needs --backup <file>, the backup taken first.'
    file = Path(path)
    if not file.is_file():
        return f'There is no backup file at {path}.'
    with file.open('rb') as f:
        head = f.read(256)
    if not (head.startswith(CUSTOM) or PLAIN in head):
        return f'{path} is not a pg_dump file.'
    if time.time() - file.stat().st_mtime > MAX_AGE_HOURS * 3600:
        return f'The backup {path} is more than {MAX_AGE_HOURS} hours old.'
    return ''


def asked_to_apply(command, options) -> bool:
    """False on a bare run. With --apply: prints the backup command, then refuses unless --backup names a
    pg_dump file made in the last day. Asked before the command reads or writes anything."""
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
