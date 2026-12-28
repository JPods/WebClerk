"""Alice's notices to the system administrator are door saves, one open Action each (L7b-005, L7c-023, L9-011)."""
import re
from pathlib import Path

import pytest

from apps.core.models import Action, Contact
from apps.core.services import alice_action

APPS = Path(__file__).resolve().parents[1] / 'apps'
TELLERS = ('core/services/flagged_delete.py', 'core/services/security_check.py', 'core/services/reports_reps.py',
           'core/services/system_admin.py', 'core/services/bundle_import.py', 'docs/services/review_queue.py',
           'sync/services/connection_sunset.py')


@pytest.mark.parametrize('name', TELLERS)
def test_no_teller_writes_an_action_past_the_door(name):
    assert not re.search(r'\bAction\(|\baction\.save\(|\bconnection\.save\(', (APPS / name).read_text())


@pytest.mark.django_db
def test_it_is_saved_by_the_door_told_anew_and_closed(monkeypatch):
    from apps.core.services import save
    seen, real = [], save.save_record
    monkeypatch.setattr(save, 'save_record', lambda actor, data, **k: (seen.append((actor.kind, actor.source, k['model_key'])),
                                                                       real(actor, data, **k))[1])
    admin = Contact.objects.create(email='ada@example.test', role='admin')
    said = dict(to=admin.pk, title='Two waiting', body='Look at them.')
    first = alice_action.tell('alice-test', 'A test', facts={'waiting': 2, 'signs': 1}, priority=2, **said)
    assert alice_action.open_one('alice-test') == first and first.assigned_to[0]['id'] == admin.pk
    Action.objects.filter(pk=first.pk).update(priority=1)                       # a person raised it
    again = alice_action.tell('alice-test', 'A test', facts={'waiting': 1}, priority=2, action=first,
                              **{**said, 'title': 'One waiting'})
    assert (again.pk, again.priority, again.refs['alice']) == (first.pk, 1, {'waiting': 1})
    assert again.action['en'] == 'One waiting' and again.version > first.version
    alice_action.close(again)
    again.refresh_from_db()
    assert again.status == 'complete' and again.dt_completed and alice_action.open_one('alice-test') is None
    assert seen == [('system', 'alice', 'action')] * 3
