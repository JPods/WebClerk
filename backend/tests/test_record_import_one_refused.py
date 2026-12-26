"""record_import runs inside its caller's transaction (load_demo_data): each row has a savepoint of its own."""
import uuid

import pytest

pytestmark = pytest.mark.django_db


def test_a_setting_the_database_refuses_leaves_the_others_standing(monkeypatch):
    """The settings load inside the bundle's transaction: one refused row must not end it."""
    from django.db import connection
    from apps.core.models import Setting
    from apps.core.services.record_import import import_records
    save = Setting.save

    def refused_once(self, *args, **kwargs):
        if self.ida == 'bad':
            connection.cursor().execute('SELECT 1/0')
        return save(self, *args, **kwargs)
    monkeypatch.setattr(Setting, 'save', refused_once)
    row = {'scope': 'system', 'parent_model': '', 'config': {}, 'purpose': 'wc:two'}
    done = import_records('core.Setting', [{**row, 'uuid': str(uuid.uuid4()), 'ida': ida, 'name': ida}
                                           for ida in ('bad', 'good')], match_on=('uuid',))
    assert len(done['errors']) == 1 and Setting.objects.filter(ida='good').exists()
