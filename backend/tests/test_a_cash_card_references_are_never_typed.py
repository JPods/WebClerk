"""A person may not type a gateway and a transaction id on a Cash they record by hand (Bill, Q866: "No").

The card references of a Cash (its processor, the processor's transaction ids and answer, the card's last four digits
and authorization code) are written only by a card payment taken through WebClerk. A new Cash, a change to one or a
bundle row that carries them is refused and told where an outside reference goes: reference_number. Typed in, the Cash
read as a card payment WebClerk took, and Refund card asked the processor for a transaction this system never made
(scrub-gateway S7)."""
import uuid
from decimal import Decimal

import pytest

from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer
from apps.transactions.models import Cash
from tests.test_cash_commands import _pay, _payservice_cash, _spreedly, gateway, invoice  # noqa: F401
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
SYS = Actor.system()
TYPED = [{'gateway': 'spreedly'}, {'gateway': 'stripe', 'gateway_transaction_id': 'tok_typed', 'status': 'complete'},
         {'gateway_transaction_id': 'tok_typed'}, {'gateway_payment_intent_id': 'pi_typed'},
         {'gateway_response': {'succeeded': True}}]


@pytest.fixture
def payer(db):
    return Customer.objects.create(company='zz Terminal Payer')


def _refused(save) -> Refused:
    with pytest.raises(Refused) as refused:
        save()
    assert refused.value.code == 'card_reference_typed', refused.value.message
    said = refused.value.message
    assert 'reference_number' in said and 'leave gateway at manual' in said and 'nothing was changed' in said
    assert refused.value.details['put_it_in'] == 'reference_number'
    return refused.value


@pytest.mark.parametrize('typed', TYPED)
def test_a_new_cash_with_card_references_typed_in_is_refused(payer, typed):
    before = Cash.objects.count()
    refusal = _refused(lambda: save_record(SYS, {'model_name': 'cash', 'customer_id': payer.pk, 'amount': '40.00', 'method': 'card', **typed}))
    assert set(refusal.details['fields']) == set(typed) - {'status'} and Cash.objects.count() == before


@pytest.mark.parametrize('typed', TYPED)
def test_a_cash_recorded_by_hand_is_not_given_card_references_later(payer, typed):
    cash = save_record(SYS, {'model_name': 'cash', 'customer_id': payer.pk, 'amount': '40.00', 'method': 'card'}).obj
    _refused(lambda: save_record(SYS, {'model_name': 'cash', 'id': cash.pk, **{k: v for k, v in typed.items() if k != 'status'}}))
    cash.refresh_from_db()
    assert (cash.gateway, cash.gateway_transaction_id, cash.gateway_payment_intent_id, cash.gateway_response) == ('manual', '', '', None)


def test_the_request_a_person_sends_is_refused_and_the_outside_reference_is_saved_where_it_says(client, django_user_model, payer):
    sign_in(client, django_user_model.objects.create_user(email='zz-card-ref@wc.test', password='x', username='', role='admin'))
    made = client.post('/wcapi/cash/', {}, content_type='application/json')           # the new verb: saved empty, for its id
    assert made.status_code in (200, 201), made.content
    cash_id = Cash.objects.order_by('-pk').values_list('pk', flat=True).first()
    body = {'customer_id': payer.pk, 'amount': '40.00', 'method': 'card', 'gateway': 'spreedly', 'gateway_transaction_id': 'tok_typed'}
    answer = client.put(f'/wcapi/cash/{cash_id}/', body, content_type='application/json')
    assert answer.status_code == 400 and 'reference_number' in answer.content.decode(), answer.content
    cash = Cash.objects.get(pk=cash_id)
    assert (cash.gateway, cash.gateway_transaction_id, cash.amount) == ('manual', '', Decimal('0'))
    answer = client.put(f'/wcapi/cash/{cash_id}/', {'customer_id': payer.pk, 'amount': '40.00', 'method': 'card', 'gateway': 'manual',
                                                    'gateway_transaction_id': '', 'reference_number': 'TERMINAL-7781'},
                        content_type='application/json')
    assert answer.status_code == 200, answer.content
    cash.refresh_from_db()
    assert (cash.gateway, cash.reference_number, cash.amount) == ('manual', 'TERMINAL-7781', Decimal('40.00'))
    # It is a payment by hand: Refund card has nothing to send for it.
    with pytest.raises(Refused) as refused:
        run_command(SYS, 'refund', 'cash', cash.pk, {})
    assert refused.value.code == 'cash_not_refundable'


def test_a_bundle_row_with_card_references_is_refused(payer):
    from apps.sync.services import bundle_import
    row = {'model_name': 'cash', 'uuid': str(uuid.uuid4()), 'amount': '40.00', 'method': 'card', 'gateway': 'spreedly',
           'gateway_transaction_id': 'tok_from_a_file', '_points_to': {'customer': str(payer.uuid)}}
    _refused(lambda: bundle_import._save_row(Actor.system(source='bundle'), row))
    assert not Cash.objects.filter(gateway_transaction_id='tok_from_a_file').exists()


def test_the_cards_last_four_and_authorization_code_are_not_taken_from_a_save(payer):
    before = Cash.objects.count()
    refusal = _refused(lambda: save_record(SYS, {'model_name': 'cash', 'customer_id': payer.pk, 'amount': '40.00', 'method': 'card',
                                                 'refs': {'card': {'last4': '4242', 'auth_code': 'A1'}}}))
    assert refusal.details['fields'] == ['refs.card'] and Cash.objects.count() == before


def test_a_card_payment_taken_through_webclerk_still_carries_its_references_and_saves(invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert cash.gateway == 'spreedly' and cash.gateway_transaction_id and cash.status == 'complete'
    # The form sends back what it was served; nothing changed, so nothing is refused.
    save_record(SYS, {'model_name': 'cash', 'id': cash.pk, 'gateway': cash.gateway, 'gateway_transaction_id': cash.gateway_transaction_id,
                      'gateway_payment_intent_id': cash.gateway_payment_intent_id, 'reference_number': 'our note'})
    cash.refresh_from_db()
    assert cash.reference_number == 'our note'
    # Its processor is not typed away either: a charged Cash made manual could be canceled without a refund.
    with pytest.raises(Refused) as refused:
        save_record(SYS, {'model_name': 'cash', 'id': cash.pk, 'gateway': 'manual'})
    assert refused.value.code == 'card_reference_typed'
