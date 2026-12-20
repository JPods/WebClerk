"""claim_connections — say which Connections this database uses.

    python manage.py claim_connections                              # list them, with their owners; writes nothing
    python manage.py claim_connections --database wc_demo           # claim every one that names no owner
    python manage.py claim_connections --database wc_demo --id 70   # take over this one, whoever owns it

A Connection sends nothing until the database it is in owns it (connections.require_own). One made
here is owned from the start; this is for those made before owners were kept, and for a database
that was moved to another server. It is a command and not a migration because a migration runs on a
restored copy too, and would hand the copy the original's mail login.

--database names the database you mean to write. It must be the one this process is connected to:
a command typed against the wrong .env stops there. One owned by another database is never taken
over with the rest, only by its --id.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = 'List the Connections and their owners; with --database, claim those that name none (or each --id)'
    requires_system_checks = []          # the check this command answers would be printed before it

    def add_arguments(self, parser):
        parser.add_argument('--database', default='', help='the name of the database you mean: it must be this one')
        parser.add_argument('--id', type=int, action='append', default=[],
                            help='claim this Connection, even from another owner (may be repeated)')

    def handle(self, *args, **opts):
        from apps.sync.models import Connection
        from common import this_database
        try:
            here = this_database.identity()
        except this_database.NoIdentity as e:
            raise CommandError(str(e))
        named, ids = opts['database'], opts['id']
        if ids and not named:
            raise CommandError('Nothing claimed: name the database too, with --database.')
        if named and named != this_database.name():
            raise CommandError(f'Nothing claimed: this is database {this_database.name()}, not {named}.')

        with transaction.atomic():
            rows = list(Connection.objects.select_for_update().order_by('pk'))
            unknown = sorted(set(ids) - {c.pk for c in rows})
            if unknown:
                raise CommandError(f"Nothing claimed: no Connection {', '.join(map(str, unknown))}.")
            claimed = 0
            self.stdout.write(f'This database is {here}')
            for conn in rows:
                was = conn.owned_by
                mine = was == here
                if named and not mine and (conn.pk in ids if ids else not was):
                    conn.own()
                    conn.save(update_fields=['owned_by', 'dt_modified', 'version'])
                    claimed += 1
                    state = f'claimed (was {was or "no owner"})'
                else:
                    state = 'this database' if mine else (f'belongs to {was}' if was else 'no owner')
                on = 'on ' if conn.is_active and conn.status == 'active' else 'off'
                self.stdout.write(f'  {conn.pk:>5}  {on}  {conn.name}: {state}')
        self.stdout.write(f'Claimed {claimed}.' if named
                          else 'Listed only. To claim those with no owner: --database ' + this_database.name())
