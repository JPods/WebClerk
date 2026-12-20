"""restore_definition_access: what a forced seed took from action and contact, put back (2026-12-20)."""
import copy
from io import StringIO

import pytest
from django.core.management import call_command

from apps.core.services import access
from tests.test_seed_keeps_access import _definition, _shipped

pytestmark = pytest.mark.django_db


def test_the_restore_shows_first_then_puts_back_only_what_was_taken():
    from apps.core.management.commands.restore_definition_access import COMMENTS
    stored = {}
    for model in ('action', 'contact'):
        config = _shipped(model)
        config['access'] = access.default_access(model)         # as the old seed left it
        config.pop('help')
        for name in COMMENTS:
            config['behaviors'].pop(name)
        stored[model] = _definition(model, config)
    was = {m: copy.deepcopy(s.config) for m, s in stored.items()}

    out = StringIO()
    call_command('restore_definition_access', stdout=out)
    assert 'Nothing written' in out.getvalue() and 'access.roles.sales' in out.getvalue()
    for model, setting in stored.items():
        setting.refresh_from_db()
        assert setting.config == was[model]

    call_command('restore_definition_access', apply=True, stdout=StringIO())
    for model, setting in stored.items():
        setting.refresh_from_db()
        shipped = _shipped(model)
        assert setting.config['access'] == {**shipped['access'], 'sets': {**shipped['access']['sets'], 'all': was[model]['access']['sets']['all']}}
        assert setting.config['help'] == shipped['help']
        rest = lambda c: {k: v for k, v in c.items() if k not in ('access', 'help', 'behaviors')}  # noqa: E731
        assert rest(setting.config) == rest(was[model])
        assert setting.config['behaviors'] == {**was[model]['behaviors'], **{n: shipped['behaviors'][n] for n in COMMENTS}}

    again = StringIO()
    call_command('restore_definition_access', stdout=again)
    assert again.getvalue().count(': 0 changes') == 2
