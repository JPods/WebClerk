"""Leaves the server keeps: no person's save moves them, an admin's included (2026-11-29).

document config.quarantine is what the download gate reads; a role that could set sanitized or
athena_cleared would release a file unchecked. receipt allocations.spread and totals.unallocated
are the landed-cost spread's note and totals_compute's figure. The charges a person enters,
allocations.freight and the rest, stay editable.
"""
import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor
from apps.core.services.save import not_saved_message, save_record

pytestmark = pytest.mark.django_db


def _admin():
    return Actor(user=Contact.objects.create(email='kept-admin@example.com', role='admin'), kind='user')


def _quarantined():
    from apps.docs.models import Document
    from apps.docs.services.document_sanitizer import default_quarantine
    return Document.objects.create(name='q.pdf', security_level=1,
                                   config={'quarantine': default_quarantine()},
                                   path={'storage': 'quarantine', 'key': 'q/q.pdf'})


@pytest.mark.parametrize('payload', [
    {'config': {'quarantine': {'sanitized': True, 'athena_cleared': True, 'status': 'cleared'}}},
    {'config.quarantine': {'sanitized': True, 'athena_cleared': True}},
    {'config.quarantine.athena_cleared': True},
])
def test_no_save_releases_a_quarantined_document(payload):
    from apps.docs.services.document_sanitizer import is_downloadable
    actor, doc = _admin(), _quarantined()
    before = dict(doc.config['quarantine'])
    out = save_record(actor, {'description': 'x', **payload}, model_key='document', record_id=doc.pk,
                      expected_version=doc.version)
    doc.refresh_from_db()
    assert doc.config['quarantine'] == before and not is_downloadable(doc)
    assert doc.description == 'x'
    assert 'config.quarantine' in str(out)


def test_an_echo_of_the_stored_quarantine_says_nothing():
    actor, doc = _admin(), _quarantined()
    out = save_record(actor, {'description': 'y', 'config': {'quarantine': dict(doc.config['quarantine'])}},
                      model_key='document', record_id=doc.pk, expected_version=doc.version)
    assert 'config.quarantine' not in str(out)


def _receipt():
    from apps.transactions.models import Receipt
    return Receipt.objects.create(security_level=1, allocations={'freight': 0.0, 'spread': {'freight': {'by': 'system'}}})


def test_the_spread_note_and_unallocated_do_not_move():
    from apps.transactions.models import Receipt
    actor, receipt = _admin(), _receipt()
    out = save_record(actor, {'allocations': {'freight': 0.0, 'spread': {'freight': {'by': 'me'}}},
                              'totals': {'unallocated': {'freight': 999.0}}},
                      model_key='receipt', record_id=receipt.pk, expected_version=receipt.version)
    receipt = Receipt.objects.get(pk=receipt.pk)
    assert receipt.allocations['spread'] == {'freight': {'by': 'system'}}
    assert (receipt.totals or {}).get('unallocated', {}).get('freight') != 999.0
    assert 'allocations.spread' in str(out)


@pytest.mark.parametrize('model', ['invoice', 'order', 'purchase', 'quote', 'workorder'])
def test_the_other_documents_keep_them_too(model):
    from apps.core.services.save import SERVER_KEPT_LEAVES
    assert set(SERVER_KEPT_LEAVES[model]) == {'allocations.spread', 'totals.unallocated', 'dt_completed',
                                              'config.signoff'}  # Q528; the lead, 2026-12-26


def test_an_order_save_does_not_write_a_spread_note():
    from apps.transactions.models import Order
    actor = _admin()
    order = Order.objects.create(security_level=1, allocations={})
    out = save_record(actor, {'allocations': {'spread': {'freight': {'by': 'me'}}}},
                      model_key='order', record_id=order.pk, expected_version=order.version)
    order.refresh_from_db()
    assert 'spread' not in (order.allocations or {}) and 'allocations.spread' in str(out)


INLINE = {'inline_content_b64': 'YWRkZWQ=', 'inline_encoding': 'base64', 'inline_size_bytes': 5}


@pytest.mark.parametrize('payload', [
    {'mime_type': 'text/html'},
    {'config': dict(INLINE)},
    {f'config.{leaf}': value for leaf, value in INLINE.items()},
    {'config': {'upload': {'portal': False}}},
    {'config.upload.portal': False},
])
@pytest.mark.parametrize('role', ['admin', 'sales', 'superuser'])
def test_no_save_changes_what_a_document_is_or_holds(role, payload):
    """L7c-016, L7c-017: the type, the bytes in the record and who sent it are the upload's to write."""
    from apps.docs.models import Document
    who = Contact.objects.create(email=f'kept-{role}@example.com', role='admin' if role == 'superuser' else role,
                                 is_superuser=role == 'superuser')
    if role == 'sales':                    # the widest edit list a role could be given
        from tests.test_order_commands import _grant
        leaves = ['id', 'description', 'mime_type', 'config.upload.portal'] + [f'config.{leaf}' for leaf in INLINE]
        _grant('document', 'sales', {'view': leaves, 'edit': leaves[1:], 'scope': {}})
    doc = _quarantined()
    config = {**doc.config, 'upload': {'contact_id': 1, 'role': 'customer', 'portal': True, 'dt': 1}}
    Document.objects.filter(pk=doc.pk).update(mime_type='text/plain', config=config)
    doc.refresh_from_db()
    out = save_record(Actor(user=who, kind='user'), {'description': 'x', **payload}, model_key='document',
                      record_id=doc.pk, expected_version=doc.version)
    after = Document.objects.get(pk=doc.pk)
    assert after.mime_type == 'text/plain' and after.config['upload'] == config['upload']
    assert not any(after.config.get(leaf) for leaf in INLINE)
    assert 'Not saved' in str(out)


def test_a_save_that_names_config_on_an_uploaded_document_is_taken():
    """L7c-027: the schema names every leaf the upload, the review and the stamp write."""
    from apps.docs.models import Document
    from apps.docs.services.document_sanitizer import default_quarantine
    doc = _quarantined()
    config = {'upload': {'contact_id': 1, 'role': 'admin', 'portal': False, 'dt': 1}, 'quarantine': {
        **default_quarantine(), 'status': 'rejected', 'uploaded_by': 1, 'legacy': True, 'athena_checks': ['type'],
        'cleared_from': 'athena', 'rejected_by': 1, 'rejected_at': 1, 'stamp': {'issuer': 'athena', 'when': 1},
        'stamp_failed': 'no_stamp', 'stamp_failures': [{'code': 'no_stamp', 'at': 1}], 'hq_reported': ['rule']}}
    Document.objects.filter(pk=doc.pk).update(config=config)
    doc.refresh_from_db()
    save_record(_admin(), {'config': {'note': 'seen'}}, model_key='document', record_id=doc.pk,
                expected_version=doc.version)
    after = Document.objects.get(pk=doc.pk).config
    assert after['note'] == 'seen' and after['quarantine'] == config['quarantine'] and after['upload'] == config['upload']


def _forged(form, leaf, value):
    return {'update': {'config': {'mode': 'update', 'value': {leaf: value}}},
            'insert': {'config': {'mode': 'insert', 'value': {leaf: value}}},
            'task': {'config': {'task': 'update', 'value': {leaf: value}}},
            'delete': {'config': {'mode': 'delete'}},
            'delete by task': {'config': {'task': 'delete'}}}[form]


@pytest.mark.parametrize('role', ['admin', 'superuser'])
@pytest.mark.parametrize('form', ['update', 'insert', 'task', 'delete', 'delete by task'])
@pytest.mark.parametrize('kind', ['document', 'action'])
def test_a_kept_leaf_does_not_move_in_the_mode_and_value_form(kind, form, role):
    """Review of fix/w21, F1: the strip looked for the leaf beside mode and value, not inside value,
    and a delete of the whole field took the leaf with it."""
    from apps.core.models.action import Action
    who = Actor(user=Contact.objects.create(email=f'form-{role}@example.com', role='admin',
                                            is_superuser=role == 'superuser'), kind='user')
    if kind == 'document':
        record, leaf, forged = _quarantined(), 'quarantine', {'sanitized': True, 'athena_cleared': True}
    else:
        record, leaf, forged = Action.objects.create(action={'en': 'Claim'}), 'serial', {'chargeable': False}
        Action.objects.filter(pk=record.pk).update(config={'serial': {'serial_id': 1, 'chargeable': True}})
        record.refresh_from_db()
    before = dict(record.config[leaf])
    out = save_record(who, {'description': 'x' if kind == 'document' else {'en': 'x'}, **_forged(form, leaf, forged)},
                      model_key=kind, record_id=record.pk, expected_version=record.version)
    record.refresh_from_db()
    assert record.config[leaf] == before
    assert record.description == ('x' if kind == 'document' else {'en': 'x'})
    assert 'Not saved' in str(out)


@pytest.mark.parametrize('sent', [[], {'mode': 'update', 'value': []}])
def test_a_list_in_the_place_of_a_field_with_a_kept_leaf_is_refused(sent):
    """allocations has no schema of its own to refuse it, and the list took the spread's note with it."""
    from apps.core.services.door import Refused
    from apps.transactions.models import Receipt
    who = Actor(user=Contact.objects.create(email='list@example.com', role='admin', is_superuser=True), kind='user')
    receipt = _receipt()
    with pytest.raises(Refused) as refused:
        save_record(who, {'allocations': sent}, model_key='receipt', record_id=receipt.pk, expected_version=receipt.version)
    assert refused.value.status == 400 and 'allocations' in refused.value.message
    assert Receipt.objects.get(pk=receipt.pk).allocations['spread'] == {'freight': {'by': 'system'}}


def test_the_mode_and_value_form_still_saves_what_is_beside_a_kept_leaf():
    from apps.docs.models import Document
    who = Actor(user=Contact.objects.create(email='beside@example.com', role='admin', is_superuser=True), kind='user')
    doc = _quarantined()
    out = save_record(who, {'config': {'mode': 'update', 'value': {'note': 'seen', 'quarantine': dict(doc.config['quarantine'])}}},
                      model_key='document', record_id=doc.pk, expected_version=doc.version)
    after = Document.objects.get(pk=doc.pk)
    assert after.config['note'] == 'seen' and after.config['quarantine'] == doc.config['quarantine']
    assert 'Not saved' not in str(out)
    bare = Document.objects.create(name='b.pdf', security_level=1)
    Document.objects.filter(pk=bare.pk).update(config={'note': 'old'})      # holds no kept leaf: may be cleared
    bare.refresh_from_db()
    save_record(who, {'config': {'mode': 'delete'}}, model_key='document', record_id=bare.pk, expected_version=bare.version)
    assert 'note' not in (Document.objects.get(pk=bare.pk).config or {})


PENDING = {'required': True, 'status': 'pending', 'approvals': [], 'assigned_to': [{'contact_id': 7, 'name': 'Ada'}]}


@pytest.mark.parametrize('payload', [
    {'config': {'signoff': {'status': 'approved'}}},
    {'config.signoff.status': 'approved'},
    {'config.signoff': {'required': False}},
    {'config': {'mode': 'update', 'value': {'signoff': {'status': 'approved'}}}},
    {'config': {'mode': 'delete'}},
])
@pytest.mark.parametrize('role', ['admin', 'sales'])
@pytest.mark.parametrize('kind', ['order', 'invoice'])
def test_no_save_writes_an_approval(kind, role, payload):
    """The release of a document waiting for approval reads config.signoff.status."""
    from apps.transactions.models import Invoice, Order
    from apps.transactions.services.validate_status import record_signoff, validate_transition
    if role == 'sales':                    # the widest edit list a role could be given
        from tests.test_order_commands import _grant
        _grant(kind, 'sales', {'view': ['@all'], 'edit': ['@all'], 'scope': {}})
    who = Actor(user=Contact.objects.create(email=f'signoff-{role}@example.com', role=role), kind='user')
    Model = {'order': Order, 'invoice': Invoice}[kind]
    doc = Model.objects.create(security_level=1, status='signoff-request')
    Model.objects.filter(pk=doc.pk).update(config={'signoff': PENDING})
    doc.refresh_from_db()
    out = save_record(who, payload, model_key=kind, record_id=doc.pk, expected_version=doc.version)
    doc = Model.objects.get(pk=doc.pk)
    assert doc.config['signoff'] == PENDING and 'Not saved: config' in str(out)
    assert any('approvals' in e for e in validate_transition(doc, kind, 'released').errors)
    record_signoff(doc, 7, 'Ada')          # the approval's own writer still writes it
    doc = Model.objects.get(pk=doc.pk)
    assert doc.config['signoff']['status'] == 'approved'
    assert not any('approvals' in e for e in validate_transition(doc, kind, 'released').errors)
