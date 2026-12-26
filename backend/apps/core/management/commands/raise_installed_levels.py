"""Raise what an installation was given at security_level 0, so that employees can read it.

Seeds, migrations and bundles wrote Settings, Reports, terms, accounts, currencies and tags past the save
door, at the column's old default, 0: only an admin could read them. New ones are made at 1; a database
installed before that keeps its rows, and this raises them.

It reports, and writes nothing, unless --apply is given. Read the list first: a row hidden on purpose is
at 0 too, and nothing tells the two apart. --apply raises every row listed from 0 to 1, of these models
only and never a row above 0, and writes one Log entry with the number of every row it raised.
(set_security_level sets every table, items too.) Leave a row out with --except, once for each.

A row whose config holds a password, key or token is never raised, and is named: every employee would
read it. Take the value out (it belongs in a Connection), then run this again.

Email records at 0 are reported apart. --emails, with --apply, gives each the level of its contact, as a
new one gets; one with no contact, or whose contact is itself at 0, stays as it is.

Contacts at 0 (a web inquiry's, a registration's, before those were made at 1) are only listed, with their
customer. Some may be hidden on purpose: an admin raises each by hand, in the contact.

Settings that are there twice (one purpose and ida) are only listed: an admin keeps the right one.

    python manage.py raise_installed_levels
    python manage.py raise_installed_levels --apply --by owner@example.com [--emails]
    python manage.py raise_installed_levels --apply --by owner@example.com --except core.Setting:45 --except core.Report:7
"""
import getpass

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.signals.access_signals import credential_paths
from common.levels import NEW_RECORD_LEVEL

#: The models whose rows an installer makes, and whose default is now NEW_RECORD_LEVEL.
MODELS = ('core.Setting', 'core.Report', 'accounts.Term', 'accounts.GlAccount', 'accounts.Currency', 'docs.Tag')


class Command(BaseCommand):
    help = 'Raise installed Settings, Reports, terms, accounts, currencies and tags from level 0 to 1 (reports unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write; without it, report only')
        parser.add_argument('--by', default='', help='With --apply: the login email of the admin or superuser running it')
        parser.add_argument('--except', action='append', default=[], dest='left_out', metavar='MODEL:ID',
                            help='Leave this row at 0, as core.Setting:45. Repeat it for each row')
        parser.add_argument('--emails', action='store_true', help="With --apply: Email records at 0 take their contact's level")

    def handle(self, *args, **options):
        if options['emails'] and not options['apply']:
            raise CommandError('--emails goes with --apply; the report always shows them.')
        who = self._who(options['by']) if options['apply'] else None
        left_out = self._left_out(options['left_out'])
        with transaction.atomic():
            counts, numbers = {}, {}
            for label in MODELS:
                Model = apps.get_model(label)
                known_by = [f for f in ('purpose', 'ida', 'name') if any(c.name == f for c in Model._meta.concrete_fields)]
                raising = []
                at_0 = Model._base_manager.filter(security_level=0).order_by('pk')
                self.stdout.write(f'{label}: {at_0.count()} at 0')
                for row in at_0:
                    held = credential_paths(getattr(row, 'config', None))
                    why = (' -- left out, as asked' if row.pk in left_out.get(label, ()) else
                           f" -- NOT RAISED, holds a credential: {', '.join(held)}" if held else '')
                    said = ' '.join(str(getattr(row, f)) for f in known_by if getattr(row, f))
                    self.stdout.write(f"  {row.pk}  {said or '(no ida or name)'}{why}")
                    if not why:
                        raising.append(row.pk)
                if options['apply'] and raising:
                    counts[label] = Model._base_manager.filter(
                        pk__in=raising, security_level=0).update(security_level=NEW_RECORD_LEVEL)
                    numbers[label] = raising
            raised = self._emails(options['emails'])
            self._contacts()
            self._settings_there_twice()
            if raised:
                counts['communications.Email'], numbers['communications.Email'] = len(raised), raised
            if not options['apply']:
                self.stdout.write('Report only: nothing is written. Read the list, then add --apply --by <login email>.')
                return
            if not counts:
                self.stdout.write('Nothing to raise.')
                return
            from apps.core.models.log import Log
            Log.write('audit', 'levels_raised', user=who, name='raise_installed_levels',
                      details={'from': 0, 'raised': counts, 'ids': numbers, 'shell_user': getpass.getuser()})
        self.stdout.write(self.style.SUCCESS(f"Raised: {', '.join(f'{label} {n}' for label, n in counts.items())}."))

    @staticmethod
    def _left_out(asked) -> dict:
        """{model: {row numbers}} from --except. A row that is not at 0 here is a mistake in the number."""
        out = {}
        for text in asked:
            label, _, number = text.partition(':')
            if label not in MODELS or not number.isdigit():
                raise CommandError(f'--except {text}: write it as MODEL:ID, with one of {", ".join(MODELS)}.')
            if not apps.get_model(label)._base_manager.filter(pk=int(number), security_level=0).exists():
                raise CommandError(f'--except {text}: no such row is at 0 here. Read the list again.')
            out.setdefault(label, set()).add(int(number))
        return out

    @staticmethod
    def _who(email):
        from apps.core.models import Contact
        from apps.core.views.save_view import login_authority
        contact = Contact.objects.filter(email__iexact=email.strip(), is_active=True).first() if email.strip() else None
        if contact is None or not login_authority(contact):
            raise CommandError('--apply needs --by: the login email of an active admin or superuser here. The Log names them.')
        return contact

    def _settings_there_twice(self) -> None:
        from django.contrib.postgres.aggregates import ArrayAgg
        from apps.core.models import Setting
        twice = list(Setting._base_manager.exclude(ida__isnull=True).exclude(ida='').values('purpose', 'ida')
                     .annotate(pks=ArrayAgg('pk', ordering='pk')).filter(pks__len__gt=1).order_by('purpose', 'ida'))
        self.stdout.write(f'core.Setting: {len(twice)} there more than once. Never removed here: an admin keeps one.')
        for row in twice:
            self.stdout.write(f"  {row['purpose']} {row['ida']}: {', '.join(map(str, row['pks']))}")

    def _contacts(self) -> None:
        from apps.core.models import Contact
        rows = list(Contact._base_manager.filter(security_level=0).order_by('pk').values_list(
            'pk', 'ida', 'name_first', 'name_last', 'customer__company'))
        self.stdout.write(f'core.Contact: {len(rows)} at 0. Never raised here: an admin raises one in the contact itself.')
        for pk, ida, first, last, customer in rows:
            name = ida or f"{first or ''} {last or ''}".strip() or '(no ida or name)'
            self.stdout.write(f"  {pk}  {name}{f', customer {customer}' if customer else ''}")

    def _emails(self, apply) -> list:
        from apps.communications.models import Email
        from apps.communications.services.attention import level_with_contact
        at_0 = Email._base_manager.filter(security_level=0)
        rows = list(at_0.filter(contact__security_level__gt=0).values_list('pk', 'contact__security_level'))
        self.stdout.write(f"communications.Email: {at_0.count()} at 0, {len(rows)} of them below their contact's level")
        if not apply:
            if rows:
                self.stdout.write("  Not raised by --apply alone: --emails gives each its contact's level.")
            return []
        return [pk for pk, level in rows if Email._base_manager.filter(
            pk=pk, security_level=0).update(security_level=level_with_contact(0, level))]
