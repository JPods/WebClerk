"""The assignee: the person a customer placed a unit with, and their own login (Bill, 2026-12-01).

"When the customer creates the assignee contact record, the assignee receives a confirming email
to create the account. From then on, that contact can sign in to see the status of their serial
number(s) and any associated actions." They read an Action's status and comments.public, "but
not .process or .refs.links". Public comments are appended, never edited.
"""
import re
from datetime import datetime, timedelta, timezone

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.action import Action

pytestmark = pytest.mark.django_db


def _ms(when):
    return int(when.timestamp() * 1000)


@pytest.fixture(autouse=True)
def operations_work_serials(settings):
    # The invitation limits count in the cache. A cache of this test's own, so a run neither
    # reads nor clears the counters of a server on the same machine.
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-serial-assignee'}}
    from tests.test_order_commands import _grant
    from django.core.cache import cache
    cache.clear()
    _grant('serial', 'warehouse', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True})
    _grant('action', 'warehouse', {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True})


def _unit(customer, ida):
    from apps.products.models import Item, Serial
    item = Item.objects.create(name='Pump', ida=f'PUMP-{ida}')
    sold = datetime.now(timezone.utc) - timedelta(days=30)
    by = sold + timedelta(days=90)
    serial = Serial.objects.create(item_id=item.pk, item_ida=item.ida, serial_ida=ida, status='issued', security_level=1,
                                   warranty={'days': 365, 'dt_start': _ms(by),
                                             'dt_end': _ms(by + timedelta(days=365)), 'started_by': 'shelf-life',
                                             'shelf_life': {'days': 90, 'dt_start': _ms(sold), 'dt_end': _ms(by)}})
    serial.set_sale_links(customer=customer.pk)
    serial.save()
    return serial


def _as(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _login(**fields):
    import uuid
    return Contact.objects.create(email=f'u-{uuid.uuid4().hex[:8]}@example.com', **fields)


@pytest.fixture
def placed(django_capture_on_commit_callbacks):
    """Riverside's portal person places SN-500 with Olive. (serial, customer, olive, riverside's person)"""
    from apps.orgs.models import Customer
    customer = Customer.objects.create(company='Riverside')
    serial = _unit(customer, 'SN-500')
    buyer = _login(role='customer', customer_id=customer.pk)
    with django_capture_on_commit_callbacks(execute=True):
        response = _as(buyer).post(f'/wcapi/serial/{serial.pk}/assign/',
                                   {'email': 'olive@example.com', 'name_first': 'Olive', 'name_last': 'Owner'}, format='json')
    assert response.status_code == 200, response.content
    # The answer does not say who was attached or invited (review change 8): the records do.
    assert not {'invited', 'role', 'contact_id'} & set(response.json()['data']['result'])
    olive = Contact.objects.get(email='olive@example.com')
    assert olive.role == 'assignee' and len(mail.outbox) == 1
    serial.refresh_from_db()
    return serial, customer, olive, buyer


def _result(response):
    assert response.status_code == 200, response.content
    return response.json()['data']['result']


def _token_link():
    link = re.search(r'\S+/accept\?c=(\d+)&t=(\S+)', mail.outbox[-1].body)
    return int(link.group(1)), link.group(2)


def test_the_placed_person_becomes_an_assignee_and_is_emailed_a_link(placed):
    serial, _customer, olive, _ = placed
    assert olive.role == 'assignee' and not olive.password
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ['olive@example.com']
    assert 'Riverside placed unit SN-500 with you.' in mail.outbox[0].body
    assert _token_link()[0] == olive.pk


def test_the_link_sets_a_password_once(placed):
    _serial, _customer, olive, _ = placed
    contact_id, token = _token_link()
    import secrets
    chosen, other, short = secrets.token_urlsafe(16), secrets.token_urlsafe(16), secrets.token_hex(1)
    client = APIClient()
    weak = client.post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': short}, format='json')
    assert weak.status_code == 400 and 'validation_error' in str(weak.content)
    wrong = client.post('/wcapi/accept/', {'c': contact_id, 't': token + 'x', 'password': chosen}, format='json')
    assert wrong.status_code == 400 and 'invitation_not_valid' in str(wrong.content)
    good = client.post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': chosen}, format='json')
    assert good.status_code == 200, good.content
    olive.refresh_from_db()
    assert olive.check_password(chosen)
    again = client.post('/wcapi/accept/', {'c': contact_id, 't': token, 'password': other}, format='json')
    assert again.status_code == 400
    olive.refresh_from_db()
    assert olive.check_password(chosen)
    signed_in = client.post('/wcapi/login/', {'username': 'olive@example.com', 'password': chosen}, format='json')
    assert signed_in.status_code == 200 and signed_in.json()['data']['user']['is_portal'] is True


def test_a_contact_with_another_role_keeps_it_and_is_not_invited(django_capture_on_commit_callbacks):
    from apps.orgs.models import Customer
    customer = Customer.objects.create(company='Riverside')
    serial = _unit(customer, 'SN-501')
    Contact.objects.create(email='vendor@example.com', role='vendor')
    with django_capture_on_commit_callbacks(execute=True):
        result = _result(_as(_login(role='customer', customer_id=customer.pk)).post(
            f'/wcapi/serial/{serial.pk}/assign/', {'email': 'vendor@example.com'}, format='json'))
    # Not one of Riverside's people: not attached, not invited, and the answer says neither.
    assert 'invited' not in result and 'not_invited_because' not in result
    serial.refresh_from_db()
    assert not serial.refs['links'].get('contact')
    assert Contact.objects.get(email='vendor@example.com').role == 'vendor' and not mail.outbox


def test_a_fourth_link_to_one_person_in_a_day_is_not_sent(placed, django_capture_on_commit_callbacks):
    serial, _customer, olive, buyer = placed
    for _ in range(3):
        with django_capture_on_commit_callbacks(execute=True):
            _result(_as(buyer).post(f'/wcapi/serial/{serial.pk}/assign/', {'email': olive.email}, format='json'))
    assert len(mail.outbox) == 3        # the first placing and two more; the fourth is not sent


def test_an_assignee_sees_their_units_and_no_others(placed):
    serial, customer, olive, _ = placed
    other = _unit(customer, 'SN-502')
    rows = _as(olive).get('/wcapi/serial/').json()['data']
    rows = rows['results'] if isinstance(rows, dict) and 'results' in rows else rows
    assert [r['id'] for r in rows] == [serial.pk]
    assert set(rows[0]) <= {'id', 'serial_ida', 'item_ida', 'model_ida', 'description', 'status', 'warranty', 'site'}
    assert 'refs' not in rows[0] and 'config' not in rows[0] and 'comments' not in rows[0]
    assert _as(olive).get(f'/wcapi/serial/{other.pk}/').json()['data']['record'] is None


def test_an_assignee_places_nothing_and_does_only_claim_and_comment(placed):
    serial, _customer, olive, _ = placed
    assert _as(olive).post(f'/wcapi/serial/{serial.pk}/assign/', {'email': 'x@example.com'}, format='json').status_code == 404
    for verb in ('service', 'resolve', 'issue', 'return'):
        assert _as(olive).post(f'/wcapi/serial/{serial.pk}/{verb}/', {}, format='json').status_code == 403, verb
    for model in ('order', 'invoice', 'customer', 'cash', 'item'):
        listing = _as(olive).get(f'/wcapi/{model}/')
        assert listing.status_code in (403, 404) or not listing.json()['data'].get('results'), model


def test_the_assignee_opens_a_claim_and_reads_only_the_public_record(placed):
    serial, customer, olive, buyer = placed
    result = _result(_as(olive).post(f'/wcapi/serial/{serial.pk}/claim/', {'notes': 'It leaks at the seal.'}, format='json'))
    action = Action.objects.get(pk=result['claim_id'])
    links = action.refs['links']
    assert [l['id'] for l in links['serial']] == [serial.pk] and [l['id'] for l in links['customer']] == [customer.pk]
    assert [l['id'] for l in links['contact']] == [olive.pk]
    assert [c['mgs'] for c in action.comments['public']] == ['Claim opened. It leaks at the seal.']
    # Staff put the unit in service and note something the customer is not to read.
    _result(_as(_login(role='warehouse', is_employee=True)).post(
        f'/wcapi/serial/{serial.pk}/service/', {'notes': 'Vendor batch 7 again.'}, format='json'))
    seen = _as(olive).get(f'/wcapi/action/{action.pk}/').json()['data']
    seen = seen.get('record', seen)
    assert [c['mgs'] for c in seen['comments']['public']] == ['Claim opened. It leaks at the seal.', 'The unit is in service.']
    assert set(seen['comments']) == {'public'} and 'refs' not in seen and 'config' not in seen
    assert 'assigned_to' not in seen and 'description' not in seen
    assert 'batch 7' not in str(seen)
    # A second claim on the same unit is refused and names the Action.
    assert _as(olive).post(f'/wcapi/serial/{serial.pk}/claim/', {}, format='json').status_code == 409
    # The customer reads the same public record.
    theirs = _as(buyer).get(f'/wcapi/action/{action.pk}/').json()['data']
    theirs = theirs.get('record', theirs)
    assert len(theirs['comments']['public']) == 2 and 'process' not in theirs['comments']


def test_a_claim_is_the_assignees_on_their_own_unit_only(placed):
    serial, customer, olive, buyer = placed
    other = _unit(customer, 'SN-503')
    assert _as(olive).post(f'/wcapi/serial/{other.pk}/claim/', {}, format='json').status_code == 404
    assert _as(buyer).post(f'/wcapi/serial/{serial.pk}/claim/', {}, format='json').status_code == 403


def test_public_comments_are_added_and_never_edited(placed):
    from apps.orgs.models import Customer
    serial, _customer, olive, buyer = placed
    action_id = _result(_as(olive).post(f'/wcapi/serial/{serial.pk}/claim/', {}, format='json'))['claim_id']
    added = _result(_as(olive).post(f'/wcapi/action/{action_id}/comment/', {'text': 'Still leaking today.'}, format='json'))
    assert added['count'] == 2 and added['entry']['mgs'] == 'Still leaking today.'
    # The entry comes back as a read of the Action gives it to this role: text, time and name.
    assert set(added['entry']) == {'mgs', 'time', 'user'}
    assert Action.objects.get(pk=action_id).comments['public'][-1]['user_id'] == olive.pk
    _result(_as(buyer).post(f'/wcapi/action/{action_id}/comment/', {'text': 'We will swap it Friday.'}, format='json'))
    assert _as(olive).post(f'/wcapi/action/{action_id}/comment/', {'text': ' '}, format='json').status_code == 400
    # A save cannot change the list: public comments are in no portal edit list.
    for person in (olive, buyer):
        _as(person).patch(f'/wcapi/action/{action_id}/', {'comments': {'public': []}}, format='json')
    action = Action.objects.get(pk=action_id)
    assert [c['mgs'] for c in action.comments['public']] == ['Claim opened.', 'Still leaking today.', 'We will swap it Friday.']
    # Another customer's person, and another assignee, do not find the Action.
    stranger = _login(role='customer', customer_id=Customer.objects.create(company='Other Co').pk)
    assert _as(stranger).post(f'/wcapi/action/{action_id}/comment/', {'text': 'hello'}, format='json').status_code == 404
    assert _as(_login(role='assignee')).post(f'/wcapi/action/{action_id}/comment/', {'text': 'hello'}, format='json').status_code == 404
    assert len(Action.objects.get(pk=action_id).comments['public']) == 3


def test_resolve_writes_the_outcome_in_public(placed):
    serial, _customer, olive, _ = placed
    action_id = _result(_as(olive).post(f'/wcapi/serial/{serial.pk}/claim/', {}, format='json'))['claim_id']
    _result(_as(_login(role='warehouse', is_employee=True)).post(
        f'/wcapi/serial/{serial.pk}/resolve/', {'outcome': 'to-customer', 'notes': 'internal'}, format='json'))
    action = Action.objects.get(pk=action_id)
    assert action.status == 'complete' and action.comments['public'][-1]['mgs'] == 'Resolved. The unit is back with the customer.'
    assert 'internal' not in str(action.comments['public'])
