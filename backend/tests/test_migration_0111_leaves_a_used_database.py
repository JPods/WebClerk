"""Core 0111 raises the Settings at level 0 in a new database only: in a company's, a level may be
somebody's choice."""
import importlib

import pytest
from django.db.migrations.loader import MigrationLoader

from apps.core.models import Contact, Report, Setting

NAME = '0111_installed_rows_can_be_read'

pytestmark = pytest.mark.django_db


def test_0111_changes_no_level_where_there_is_a_contact():
    migration = importlib.import_module(f'apps.core.migrations.{NAME}')
    then = MigrationLoader(None).project_state([('core', NAME)]).apps
    Contact.objects.create(email='someone@used.example')
    held = Setting.objects.filter(purpose='wc:model').first()
    Setting.objects.filter(pk=held.pk).update(security_level=0)
    report = Report.objects.create(name='Ours', target_model='order')
    Report.objects.filter(pk=report.pk).update(security_level=0)
    before = [list(m.objects.order_by('pk').values()) for m in (Setting, Report)]
    for _ in range(2):
        migration.raise_in_a_new_database(then, None)
        assert [list(m.objects.order_by('pk').values()) for m in (Setting, Report)] == before
    assert Setting.objects.get(pk=held.pk).security_level == 0
