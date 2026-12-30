"""A payment is not put at a card processor's status by hand, and one left there has a way out (browser walk
2026-12-30, defect 25).

Accounting chose charge-unknown in the status list of a check payment and saved it. After that Settle charge answered
"no card charge whose outcome is unknown", and void, cancel and a change of status were each refused. charge-unknown,
processing and refund-unknown are written by pay and refund when a processor has not answered (Q866); a save by a
person is refused with coaching, and a Cash already at one with no card behind it is ended like any other payment."""
import pytest

from apps.core.services.delete import delete_record
from apps.core.services.door import Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash
from tests.command_roles import login, shipped_access  # noqa: F401  (a fixture)
from tests.test_an_ended_invoice_counts_nowhere import buyer  # noqa: F401
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]

TYPED = ('charge-unknown', 'processing', 'refund-unknown')


@pytest.mark.parametrize('status', TYPED)
def test_accounting_cannot_save_a_new_payment_at_it(shipped_access, buyer, status):  # noqa: F811
    client = login('accounting')[1]
    cash_id = client.post('/wcapi/cash/', {}, format='json').json()['data']['record']['id']
    answer = client.put(f'/wcapi/cash/{cash_id}/', {'type': 'cash-in', 'amount': '11.00', 'method': 'check',
                                                    'customer_id': buyer.pk, 'status': status}, format='json')
    assert answer.status_code == 400, answer.content
    body = answer.json()
    assert body['error']['code'] == 'gateway_status_typed'
    assert f'Status {status} is written by WebClerk itself' in body['message']
    assert 'a person does not set it' in body['message'] and 'leave its status as it is' in body['message']
    assert Cash.objects.get(pk=cash_id).status != status


@pytest.mark.parametrize('status', TYPED)
def test_a_payment_already_entered_cannot_be_moved_to_it(admin, buyer, status):  # noqa: F811
    cash = Cash.objects.create(customer=buyer, type='cash-in', amount=11, method='check', status='new')
    with pytest.raises(Refused) as refused:
        save_record(admin, {'id': cash.pk, 'status': status}, model_key='cash')
    assert refused.value.code in ('gateway_status_typed', 'cash_settled')
    cash.refresh_from_db()
    assert cash.status == 'new'


def _stuck(buyer, status='charge-unknown'):  # noqa: F811
    """As the walk left 1045-c and 1049-c: a check payment a save put at charge-unknown before that was refused."""
    cash = Cash.objects.create(customer=buyer, type='cash-in', amount=11, method='check', status='new', purpose='payment')
    Cash.objects.filter(pk=cash.pk).update(status=status)
    cash.refresh_from_db()
    return cash


@pytest.mark.parametrize('way', ['void', 'canceled'])
def test_one_left_there_by_hand_is_ended_by_a_save(admin, buyer, way):  # noqa: F811
    cash = _stuck(buyer)
    save_record(admin, {'id': cash.pk, 'status': way}, model_key='cash')
    cash.refresh_from_db()
    assert cash.status == way


def test_one_left_there_by_hand_is_deleted(admin, buyer):  # noqa: F811
    cash = _stuck(buyer)
    delete_record(admin, 'cash', cash.pk)
    assert not Cash.objects.filter(pk=cash.pk).exists()


def test_settle_charge_on_it_says_the_way_out(admin, buyer):  # noqa: F811
    cash = _stuck(buyer)
    with pytest.raises(Refused) as refused:
        run_command(admin, 'settle_charge', 'cash', cash.pk, {'outcome': 'charged', 'reference': 'r-1'})
    said = refused.value.message
    assert refused.value.code == 'no_charge_to_settle'
    assert 'was set by hand' in said and 'set its status to void or canceled and save, or delete it' in said


def test_a_charge_really_in_doubt_still_waits_for_settle_charge(admin, buyer):  # noqa: F811
    cash = Cash.objects.create(customer=buyer, type='cash-in', amount=60, method='card', status='released')
    Cash.objects.filter(pk=cash.pk).update(gateway='spreedly', status='charge-unknown')
    with pytest.raises(Refused) as refused:
        save_record(admin, {'id': cash.pk, 'status': 'canceled'}, model_key='cash')
    assert refused.value.code == 'cannot_go_back' and 'Workflow, Settle charge' in refused.value.message
