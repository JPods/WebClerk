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


@pytest.mark.parametrize('leaf, value', [
    ('path', {'storage': 'quarantine', 'key': 'exports/a'}), ('config.quarantine', {'status': 'sanitized', 'sanitized': True}),
    ('mime_type', 'image/png'), ('config.inline_content_b64', 'eA==')])
def test_no_one_unlocks_what_decides_which_file_is_served(actors, leaf, value):
    """Review of 01df9c58, U1: a superuser who marked a file checked, or aimed the record at another, had it served."""
    from apps.docs.models import Document
    doc = Document.objects.create(name='p.pdf', security_level=1, path={'storage': 'local', 'key': 'a'},
                                  config={'quarantine': {'status': 'failed', 'sanitized': False}})
    before = Document.objects.values('path', 'config', 'mime_type').get(pk=doc.pk)
    top, _, rest = leaf.partition('.')
    payload = {'model_name': 'document', 'id': doc.pk, top: {rest: value} if rest else value}
    with pytest.raises(Refused) as refused:
        save_record(actors['su'], {**payload, '_unlock': [leaf]})
    assert refused.value.code == 'unlock_unknown'
    said = str(save_record(actors['su'], payload))
    assert Document.objects.values('path', 'config', 'mime_type').get(pk=doc.pk) == before
    assert f'Not saved: {leaf}' in said and '_unlock' not in said          # not told to do what is refused


def test_a_computed_total_is_not_unlocked(actors):
    from apps.transactions.models import Receipt
    receipt = Receipt.objects.create(security_level=1)
    with pytest.raises(Refused) as refused:
        save_record(actors['su'], {'model_name': 'receipt', 'id': receipt.pk, 'totals': {'unallocated': 5},
                                   '_unlock': ['totals.unallocated']})
    assert refused.value.code == 'unlock_unknown'


def test_a_key_beneath_a_kept_leaf_is_coached_with_the_name_unlock_takes(actors):
    action = _claimed()
    said = str(save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'config.serial.chargeable': False}))
    assert 'Not saved: config.serial.chargeable' in said and '["config.serial"]' in said


def test_an_unlock_that_cannot_be_logged_changes_nothing(actors, monkeypatch):
    from apps.core.models.log import Log

    def broken(*args, **kwargs):
        raise RuntimeError('the log is not writable')
    monkeypatch.setattr(Log, 'write', broken)
    action = _claimed()
    with pytest.raises(RuntimeError):
        save_record(actors['su'], {'model_name': 'action', 'id': action.pk, '_unlock': ['config.serial'],
                                   'config': {'serial': {'chargeable': False}}})
    action.refresh_from_db()
    assert action.config['serial']['chargeable'] is True


def _time_entry_and_line(contact_id):
    from apps.transactions.models import Invoice, InvoiceLine, TimeEntry
    line = InvoiceLine.objects.create(invoice=Invoice.objects.create(security_level=1), line_number=1)
    entry = TimeEntry.objects.create(security_level=1, contact_id=contact_id, action_id=_action().pk, hours=1,
                                     dt_begin=1_760_000_000_000)
    return entry, line


@pytest.mark.parametrize('name', ['invoice_line', 'invoice_line_id'])
def test_a_link_is_logged_by_its_id(actors, name):
    entry, line = _time_entry_and_line(actors['su'].user_id)
    save_record(actors['su'], {'model_name': 'time_entry', 'id': entry.pk, name: line.pk, '_unlock': [name]})
    entry.refresh_from_db()
    assert entry.invoice_line_id == line.pk
    [log] = _unlock_logs(entry)
    assert log.config['changes'] == {name: {'from': None, 'to': line.pk}}
    save_record(actors['su'], {'model_name': 'time_entry', 'id': entry.pk, name: line.pk, '_unlock': [name]})
    assert len(_unlock_logs(entry)) == 1


def test_a_long_value_is_logged_by_its_size_and_fingerprint():
    from types import SimpleNamespace
    from unittest import mock
    from apps.core.models.log import Log
    from apps.core.services.save import _log_unlocked
    action = _action()
    action.config, action._unlocked = {'serial': 'secret words ' * 200}, {'config.serial'}
    with mock.patch.object(Log, 'write') as write:
        _log_unlocked(SimpleNamespace(user=None), action, 'action', {'config': {}})
    said = write.call_args.kwargs['changes']['config.serial']['to']
    assert 'secret' not in str(said) and said['characters'] > 1000 and len(said['sha256']) == 64


def test_an_unlocked_ida_is_logged_and_an_unlock_that_changes_nothing_is_not(actors):
    action = _action()
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'ida': action.ida, '_unlock': ['ida']})
    assert _unlock_logs(action) == []
    save_record(actors['su'], {'model_name': 'action', 'id': action.pk, 'ida': 'A-LOGGED', '_unlock': ['ida']})
    [log] = _unlock_logs(action)
    assert log.config['changes']['ida']['to'] == 'A-LOGGED'


@pytest.mark.parametrize('kind', ['sync_bundle', 'connection'])
def test_no_one_unlocks_where_a_payload_lies_or_which_database_owns_a_connection(actors, kind):
    from apps.sync.models import Bundle, Connection
    conn = Connection.objects.create(name='P', type='api', status='active')
    if kind == 'connection':
        record, leaf, payload = conn, 'owned_by', {'owned_by': 'another-installation/another_db'}
    else:
        record = Bundle.objects.create(connection=conn, direction='push', model_name='item',
                                       config={'payload_path': 'bundles/push/item/1.json'})
        leaf, payload = 'config.payload_path', {'config': {'payload_path': 'bundles/push/item/2.json'}}
    top = leaf.split('.')[0]
    before = type(record).objects.values(top).get(pk=record.pk)
    with pytest.raises(Refused) as refused:
        save_record(actors['su'], {'model_name': kind, 'id': record.pk, '_unlock': [leaf], **payload})
    assert refused.value.code == 'unlock_unknown'
    said = ' '.join(save_record(actors['su'], {'model_name': kind, 'id': record.pk, **payload}).messages)
    assert type(record).objects.values(top).get(pk=record.pk) == before
    assert f'Not saved: {leaf}' in said and '_unlock' not in said
