"""Opening forms for editing is one choice in one place, config.ui.detail.auto_edit (2026-12-20)."""
import importlib
import json

import pytest
from django.apps import apps

pytestmark = pytest.mark.django_db


def test_an_auto_edit_choice_in_prefs_moves_to_config_ui():
    """Migration core 0100: off stays off, and one already in config.ui stands."""
    move = importlib.import_module('apps.core.migrations.0100_auto_edit_in_one_place').move
    Contact = apps.get_model('core', 'Contact')
    def saved(prefs, config, n):
        made = Contact.objects.create(email=f'auto-edit-{n}@example.com')
        Contact.objects.filter(pk=made.pk).update(prefs=prefs, config=config)
        return made.pk
    old = lambda v: {'pinned': True, 'layout': {'detail': {'auto_edit': v}}}
    off = saved(old(False), {}, 1)
    stands = saved(old(True), {'ui': {'detail': {'auto_edit': False}, 'theme': {'active': 'light'}}}, 2)
    none = saved({'pinned': True}, {}, 3)
    move(apps, None)
    got = {pk: (p, c) for pk, p, c in Contact.objects.filter(pk__in=[off, stands, none]).values_list('pk', 'prefs', 'config')}
    assert got[off] == ({'pinned': True}, {'ui': {'detail': {'auto_edit': False}}})
    assert got[stands][1]['ui'] == {'detail': {'auto_edit': False}, 'theme': {'active': 'light'}}
    assert got[none] == ({'pinned': True}, {})
    assert 'auto_edit' not in json.dumps([p for p, _ in got.values()])
