"""What a Cash's save leaves as the server wrote it: what is left to apply (L2b-044), and what pay wrote on
it (L2b-045)."""
from decimal import Decimal

import pytest

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.transactions.models import Cash

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def owner(django_user_model):
    user = django_user_model.objects.create_superuser(
        email='cash-lock@example.com', password=None, name_first='Ca', name_last='Sh', username='')
    return Actor(user=user, kind='user')


def _cash(**more):
    return Cash.objects.create(**{'customer': Customer.objects.create(company='Buyer'), 'amount': Decimal('100'),
                                  'method': 'check', 'status': 'complete', **more})


def _save(actor, cash, **values):
    cash.refresh_from_db()
    return save_record(actor, {'id': cash.pk, 'version': cash.version, **values}, model_key='cash')


def test_what_is_left_to_apply_is_not_typed(owner):
    cash = _cash()
    out = _save(owner, cash, available='999', reference_number='chk-7')
    cash.refresh_from_db()
    assert cash.available == Decimal('100') and cash.reference_number == 'chk-7'
    assert 'available' in str(out.messages)
    with pytest.raises(Refused) as refused:                       # a computed figure: no superuser unlocks it
        _save(owner, cash, available='999', _unlock=['available'])
    assert refused.value.code == 'unlock_unknown'


def test_what_pay_wrote_is_kept(owner):
    cash = _cash(metadata={'audit_trail': [{'action': 'charged'}], 'payservice': {'amount': 10}},
                 refs={'card': {'last4': '4242'}})
    Cash.objects.filter(pk=cash.pk).update(dt_journaled=1793800000000)
    _save(owner, cash, metadata={'audit_trail': [], 'payservice': {'amount': 1}}, refs={'card': {'last4': '0000'}})
    cash.refresh_from_db()
    assert cash.metadata['audit_trail'][0]['action'] == 'charged'
    assert cash.metadata['payservice']['amount'] == 10 and cash.refs['card'] == {'last4': '4242'}
