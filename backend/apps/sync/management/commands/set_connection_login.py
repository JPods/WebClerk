"""set_connection_login — a person types a Connection's username and password at the keyboard.

    python manage.py set_connection_login                 # the active 'smtp' Connection
    python manage.py set_connection_login --test          # ... then send one message to that mailbox
    python manage.py set_connection_login --test someone@example.com
    python manage.py set_connection_login --channel smtp | --id 70

On demo data --test sends nothing: email from it goes only to a signed-in person's own demo
address (common/outbound_mail.py). Sign in, fill yours in, and release a document instead.

Why a command: encryption.credentials never leaves the server and no screen writes it, so until
2026-12-04 the only way in was the one-time move from .env (move_keys_to_connections). The mail
Connection sat active with no login and every message was refused (554, 2026-09-18 and 12-04).

The password is asked for with no echo, never taken from the command line (it would stay in the
shell history) and never printed. Other stored keys on the Connection are kept.
"""
import getpass
import sys

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Type a Connection's username and password at the keyboard; --test sends one message"

    def add_arguments(self, parser):
        parser.add_argument('--channel', default='smtp')
        parser.add_argument('--id', type=int, default=None)
        parser.add_argument('--test', nargs='?', const='', default=None, metavar='ADDRESS',
                            help='send one message after saving (default: to the username)')

    def handle(self, *args, **opts):
        from apps.sync.models import Connection
        from apps.sync.services.connections import active_connection, credentials, set_credentials

        if not sys.stdin.isatty():
            raise CommandError('Run this in a terminal and type the password when asked. '
                               'It is not read from a pipe or the command line.')
        if opts['id']:
            conn = Connection.objects.filter(pk=opts['id']).first()
            if conn is None:
                raise CommandError(f"No Connection {opts['id']}.")
        else:
            conn = active_connection(opts['channel'])
        cfg = conn.config or {}
        self.stdout.write(f"Connection {conn.pk} {conn.name}: {cfg.get('endpoint')} port {cfg.get('port')}")

        had = credentials(conn)
        username = input(f"Username [{had.get('username') or 'none'}]: ").strip() or had.get('username') or ''
        password = getpass.getpass('Password (not shown): ')
        if not username or not password:
            raise CommandError('Nothing saved: a username and a password are both needed.')

        set_credentials(conn, {**had, 'username': username, 'password': password})
        conn.save(update_fields=['encryption'])
        self.stdout.write(f'Saved the login for {username} on Connection {conn.pk}.')

        if opts['test'] is not None:
            self._send_test(opts['test'] or username)

    def _send_test(self, address: str) -> None:
        from django.conf import settings
        from common import outbound_mail
        try:
            outcome = outbound_mail.send(subject='WebClerk mail test', text='This WebClerk can send mail.',
                                         to=[address])
        except Exception as exc:
            raise CommandError(f'The login is saved, but the server refused the test: {exc}')
        if not outcome.sent:
            raise CommandError(f'The login is saved, but nothing was sent to {address}. {outcome.message}')
        self.stdout.write(f'Sent a test from {settings.DEFAULT_FROM_EMAIL} to {address}.')
