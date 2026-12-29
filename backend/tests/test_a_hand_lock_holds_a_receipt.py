"""A document locked by hand is unlocked first (Bill, 2026-12-28, Q820). A receipt answers to its lock as an
invoice does (review of release/next-20261228, M1)."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Receipt
from tests.utils import sign_in

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def boss():
    return Actor(user=Contact.objects.create(email='boss@example.com', role='admin', security_level=1))


def _document(model):
    side, cls = ('customer', Invoice) if model == 'invoice' else ('vendor', Receipt)
    org = OrgBase.objects.create(company=side, org_type=side, is_active=True)
    return cls.objects.create(**{f'{side}_id': org.pk}, status='open', totals={'total': 100.0, 'balance': 100.0})


def _refused(status, code, act):
    with pytest.raises(Refused) as refused:
        act()
    assert (refused.value.status, refused.value.code) == (status, code), refused.value.message
    return refused.value.message


def _save(actor, model, doc, **sent):
    return save_record(actor, {'model_name': model, 'id': doc.pk, **sent})


@pytest.mark.parametrize('model', ['invoice', 'receipt'])
def test_a_save_neither_forges_a_lock_nor_sets_the_status(boss, model):
    doc = _document(model)
    _refused(400, 'lock_by_command', lambda: _save(boss, model, doc, metadata={'health': {'lock': {'dt': 1, 'reason': 'forged'}}}))
    _refused(400, 'lock_by_command', lambda: _save(boss, model, doc, status='locked'))
    doc.refresh_from_db()
    assert doc.status == 'open' and not ((doc.metadata or {}).get('health') or {}).get('lock')


@pytest.mark.parametrize('model', ['invoice', 'receipt'])
def test_a_locked_one_is_unlocked_before_it_changes_or_goes(boss, model):
    doc = _document(model)
    run_command(boss, 'lock', model, doc.pk, {'reason': 'hands off'})
    for sent in ({'attention': 'ZZ'}, {'status': 'open'}, {'metadata.health.lock': None, 'status': 'open'}, {'lines': [{'quantity': {'active': 1}}]}):
        said = _refused(409, 'document_locked', lambda: _save(boss, model, doc, **sent))
        assert 'hands off' in said and 'unlock it first' in said
    _refused(409, 'document_locked', lambda: run_command(boss, 'journalize', model, doc.pk, {}))
    gone = sign_in(APIClient(), boss.user).delete(f'/wcapi/{model}/{doc.pk}/')
    assert gone.status_code == 409 and gone.json()['error']['code'] == 'document_locked', gone.content
    doc.refresh_from_db()
    assert doc.status == 'locked' and doc.metadata['health']['lock']['reason'] == 'hands off' and doc.attention != 'ZZ'

    _save(boss, model, doc, comments={'internal': [{'mgs': 'waiting'}]})          # a comment still goes through
    run_command(boss, 'unlock', model, doc.pk, {'reason': 'done'})
    _save(boss, model, doc, attention='ZZ')
    doc.refresh_from_db()
    assert (doc.status, doc.attention) == ('open', 'ZZ')
    assert sign_in(APIClient(), boss.user).delete(f'/wcapi/{model}/{doc.pk}/').status_code == 200
