"""to_<model> is the one way a document is made from a document (Bill, 2026-11-29: "Let's do the
model~verb with to_<model>"). It replaces convert: no alias, no fallback.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import verbs
from apps.core.services.door import Actor, Refused
from apps.transactions.services.convert.convert import PAIRS

pytestmark = pytest.mark.django_db


def _admin():
    user = Contact.objects.create(email=f'adm-{Contact.objects.count()}@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


@pytest.mark.parametrize('source,target', sorted(PAIRS))
def test_every_pair_is_a_verb_on_its_source(source, target):
    assert (source, f'to_{target}') in verbs.COMMANDS
    assert f'to_{target}' in verbs.VERBS


def test_convert_is_gone():
    assert 'convert' not in verbs.VERBS
    assert not any(v == 'convert' for _m, v in verbs.COMMANDS)


def test_the_convert_route_answers_404():
    from apps.transactions.models import Quote
    quote = Quote.objects.create(security_level=1)
    client, _ = _admin()
    response = client.post(f'/wcapi/quote/{quote.pk}/convert/', {'to': 'order'}, format='json')
    assert response.status_code == 404


def test_a_pair_not_in_the_registry_is_refused_naming_the_pairs_there_are():
    from apps.transactions.models import Invoice, Quote
    _client, user = _admin()
    quote = Quote.objects.create(security_level=1)
    with pytest.raises(Refused) as caught:
        verbs.run_command(Actor(user=user), 'to_receipt', 'quote', quote.pk, {})
    assert caught.value.code == 'unknown_pair'
    assert 'quote~to_order' in caught.value.message and 'quote~to_invoice' in caught.value.message
    invoice = Invoice.objects.create(security_level=1)
    with pytest.raises(Refused) as caught:
        verbs.run_command(Actor(user=user), 'to_order', 'invoice', invoice.pk, {})
    assert caught.value.message.startswith('An invoice is not made into an order.')


def test_a_to_that_disagrees_with_the_verb_is_refused():
    from apps.transactions.models import Quote
    _client, user = _admin()
    quote = Quote.objects.create(security_level=1)
    with pytest.raises(Refused) as caught:
        verbs.run_command(Actor(user=user), 'to_order', 'quote', quote.pk, {'to': 'invoice'})
    assert caught.value.code == 'to_mismatch'
