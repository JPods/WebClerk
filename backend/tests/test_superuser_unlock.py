"""Superusers change every field but uuid and id; ida and system dt_ fields unlock (Bill, 2026-09-29).

"superusers should be able to edit all fields except uuid. id and ida should normally be locked,
but unlockable by superuser. If we do not have this, they will make changes in psql database."
id does not change at all ("ida is enough"). A locked field changes only when a superuser names
it in _unlock; everyone else is refused, admins included.
"""
import pytest

from apps.core.models import Action, Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record

pytestmark = pytest.mark.django_db


@pytest.fixture
def actors():
    su = Contact.objects.create(email='su@example.com', is_superuser=True, is_staff=True)
    admin = Contact.objects.create(email='admin@example.com', role='admin', is_staff=True)
    return {'su': Actor(user=su), 'admin': Actor(user=admin)}


def _action():
    return Action.objects.create(status='open', security_level=1)


def test_a_superuser_changes_an_ida_they_unlock(actors):
    action = _action()
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'ida': 'A-FIXED',
                               '_unlock': ['ida']})
    action.refresh_from_db()
    assert action.ida == 'A-FIXED'


def test_an_ida_changed_without_unlock_is_refused(actors):
    action = _action()
    with pytest.raises(Refused) as refused:
        save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'ida': 'A-X'})
    assert refused.value.code == 'ida_locked' and '_unlock' in refused.value.message


def test_an_admin_no_longer_changes_an_ida(actors):
    action = _action()
    with pytest.raises(Refused) as refused:
        save_record(actors['admin'], {'model_name': 'action', 'id': action.pk, 'ida': 'A-Y',
                                      '_unlock': ['ida']})
    assert refused.value.code == 'unlock_superuser_only'


def test_an_echoed_ida_is_not_a_change(actors):
    action = _action()
    save_record(actors['admin'], {'model_name': 'action', 'id': action.pk, 'ida': action.ida,
                                  'status': 'active'})
    assert Action.objects.get(pk=action.pk).status == 'active'


def test_a_uuid_never_changes(actors):
    action = _action()
    with pytest.raises(Refused) as refused:
        save_record(actors['su'], {'model_name': 'action', 'id': action.pk,
                                   'uuid': '00000000-0000-0000-0000-000000000001'})
    assert refused.value.code in ('uuid_locked', 'unlock_unknown')


def test_unlock_names_only_locked_fields(actors):
    action = _action()
    for name in ('uuid', 'id', 'status', 'dt_modified'):
        with pytest.raises(Refused) as refused:
            save_record(actors['su'], {'model_name': 'action', 'id': action.pk, '_unlock': [name]})
        assert refused.value.code == 'unlock_unknown', name


def test_a_superuser_changes_a_field_no_role_lists(actors):
    """Every field but uuid and id, including the ones kept from every role's list."""
    action = _action()
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'health_rating': 3})
    assert Action.objects.get(pk=action.pk).health_rating == 3


def test_what_a_field_holds_is_still_checked(actors):
    """Reach is not validity: a typed envelope still refuses a key it does not declare."""
    action = _action()
    with pytest.raises(Refused):
        save_record(actors['su'], {'model_name': 'action', 'id': action.pk,
                                   'config': {'repair': {'note': 'set by hand'}}})


def test_the_save_that_fills_a_new_record_may_name_its_ida(actors):
    """A record being made has nothing to lock: `new`, then its first save, may carry the ida
    it came with (an import, write-through). The next save finds it locked."""
    made = save_record(actors['admin'], {'model_name': 'action'}, new=True)
    save_record(actors['admin'], {'model_name': 'action', 'id': made.obj_id, 'ida': 'IMPORTED-7'})
    assert Action.objects.get(pk=made.obj_id).ida == 'IMPORTED-7'
    with pytest.raises(Refused) as refused:
        save_record(actors['admin'], {'model_name': 'action', 'id': made.obj_id, 'ida': 'CHANGED'})
    assert refused.value.code == 'ida_locked'


def _claimed():
    action = _action()
    Action.objects.filter(pk=action.pk).update(config={'serial': {'serial_id': 1, 'chargeable': True}})
    action.refresh_from_db()
    return action


def _unlock_logs(record):
    from apps.core.models.log import Log
    return list(Log.objects.filter(purpose='audit', action='unlocked', record_id=record.pk))


@pytest.mark.parametrize('payload', [
    {'config': {'serial': {'chargeable': False}}},
    {'config.serial.chargeable': False},
    {'config': {'mode': 'update', 'value': {'serial': {'chargeable': False}}}}])
def test_a_superuser_changes_a_leaf_the_server_keeps_and_it_is_logged(actors, payload):
    """Bill, 2026-12-26: "There will be reasons Superusers many need to change protected fields.
    They are accountable for errors that create." """
    action = _claimed()
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, '_unlock': ['config.serial'], **payload})
    action.refresh_from_db()
    assert action.config['serial'] == {'serial_id': 1, 'chargeable': False}
    [log] = _unlock_logs(action)
    assert log.user_id == actors['su'].user_id
    assert log.config['changes'] == {'config.serial': {'from': {'serial_id': 1, 'chargeable': True},
                                                       'to': {'serial_id': 1, 'chargeable': False}}}


def test_a_superuser_clears_a_field_whose_kept_leaves_they_unlock(actors):
    action = _claimed()
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'config': {'mode': 'delete'},
                               '_unlock': ['config.serial']})
    action.refresh_from_db()
    assert 'serial' not in (action.config or {}) and len(_unlock_logs(action)) == 1


def test_without_the_unlock_the_leaf_stays_and_the_message_says_how(actors):
    action = _claimed()
    out = save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'config': {'serial': {'chargeable': False}}})
    action.refresh_from_db()
    assert action.config['serial']['chargeable'] is True and _unlock_logs(action) == []
    assert 'Not saved: config.serial' in str(out) and '_unlock' in str(out)


def test_a_clear_that_is_not_applied_says_so_why_and_what_to_do(actors):
    """Re-review of fix/w21, R1: it named the kept leaf alone, and said an admin could change it."""
    from apps.transactions.models import Receipt
    held = {'freight': 12.0, 'spread': {'freight': {'by': 'system'}}}
    receipt = Receipt.objects.create(security_level=1, allocations=held)
    out = save_record(actors['su'], {'model_name': 'receipt', 'id': receipt.pk, 'allocations': {'mode': 'delete'}})
    after = Receipt.objects.get(pk=receipt.pk).allocations
    assert after['freight'] == 12.0 and after['spread'] == held['spread']
    said = str(out)
    assert 'allocations was not cleared, and nothing in it changed: it holds allocations.spread, which WebClerk writes itself' in said
    assert 'Clear the other leaves by name' in said and '_unlock' in said and 'an admin can' not in said


def test_a_whole_column_the_server_keeps_is_not_called_uncleared(actors):
    from apps.docs.models import Document
    doc = Document.objects.create(name='p.pdf', security_level=1, path={'storage': 'local', 'key': 'a'})
    out = str(save_record(actors['su'], {'model_name': 'document', 'id': doc.pk, 'path': {'storage': 'local', 'key': 'b'}}))
    assert Document.objects.get(pk=doc.pk).path['key'] == 'a'
    assert 'Not saved: path. WebClerk writes it itself' in out and 'not cleared' not in out


def test_an_admin_does_not_unlock_a_kept_leaf(actors):
    action = _claimed()
    with pytest.raises(Refused) as refused:
        save_record(actors['admin'], {'model_name': 'action', 'id': action.pk, '_unlock': ['config.serial'],
                                      'config': {'serial': {'chargeable': False}}})
    assert refused.value.code == 'unlock_superuser_only'


def test_a_kept_leaf_is_unlocked_only_on_its_own_model(actors):
    with pytest.raises(Refused) as refused:
        save_record(actors['su'], {'model_name': 'action', 'id': _action().pk, '_unlock': ['config.quarantine']})
    assert refused.value.code == 'unlock_unknown'


def test_what_an_unlocked_leaf_holds_is_still_checked(actors):
    with pytest.raises(Refused):
        save_record(actors['su'], {'model_name': 'action', 'id': _claimed().pk, '_unlock': ['config.serial'],
                                   'config': {'serial': {'outcome': 'banana'}}})


def test_an_unlocked_ida_is_logged_and_an_unlock_that_changes_nothing_is_not(actors):
    action = _action()
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'ida': action.ida, '_unlock': ['ida']})
    assert _unlock_logs(action) == []
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'ida': 'A-LOGGED', '_unlock': ['ida']})
    [log] = _unlock_logs(action)
    assert log.config['changes']['ida']['to'] == 'A-LOGGED'
