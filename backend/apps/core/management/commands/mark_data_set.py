"""mark_data_set — write what this data is on the company profile (config.data_set.kind).

Usage:
    python manage.py mark_data_set demo            # says what it would change
    python manage.py mark_data_set demo --apply

The kind named must be the one ``.env`` gives (DATA_SET_KIND): a server pointed at the wrong
database is stopped here, not believed (core/services/data_set.py).
"""
from django.core.management.base import BaseCommand, CommandError
from apps.core.services import command_log


class Command(BaseCommand):
    help = "Write what this data is (live, demo, training, dev) on the company profile"

    def add_arguments(self, parser):
        parser.add_argument('kind')
        parser.add_argument('--apply', action='store_true', help='Write it (default: report only)')

    @command_log.logs_what_changed('core.Setting')
    def handle(self, *args, kind, apply=False, **options):
        from django.db import connection
        from apps.core.models import Setting
        from apps.core.services import data_set
        from apps.core.services.door import Actor
        from apps.core.services.save import save_record
        kind = kind.strip().lower()
        if kind not in data_set.KINDS:
            raise CommandError(f'{kind!r} is not a kind of data set; one of {", ".join(data_set.KINDS)}.')
        if kind != data_set.server_kind():
            raise CommandError(f'This server says its data is {data_set.server_kind()!r} (DATA_SET_KIND), '
                               f'not {kind!r}. Nothing was written.')
        profile = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
        if profile is None:
            raise CommandError('There is no active company profile to mark.')
        was = data_set.database_kind() or 'nothing'
        where = f'{connection.settings_dict["NAME"]}, company profile #{profile.pk}'
        if was == kind:
            self.stdout.write(f'{where}: already says {kind}.')
            return
        if not apply:
            self.stdout.write(f'{where}: config.data_set.kind {was} -> {kind}. Nothing written; add --apply.')
            return
        config = {**(profile.config or {}), 'data_set': {'kind': kind}}
        save_record(Actor.system(source='command'), {'id': profile.pk, 'config': config}, model_key='setting')
        if data_set.database_kind() != kind:
            raise CommandError('The company profile did not keep the kind.')
        self.stdout.write(self.style.SUCCESS(f'{where}: config.data_set.kind {was} -> {kind}.'))
