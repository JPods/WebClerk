"""A person who writes in through a public form was recorded at level 0: their inquiry's Action was on the
board and its contact, email and phone were served to no employee but an admin."""
import json
import uuid
from pathlib import Path
from unittest import mock

import pytest
from django.core import signing
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.communications.models import Address, Domain, Email, Phone
from apps.core.models import Action, Contact, Setting
from apps.orgs.models import OrgBase
from apps.sync.models import Connection
from tests.test_login_address_guard import _as, _person

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_counts():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def shipped_roles():
    """What each role reads of these models as an installation ships (settings-bundle.json)."""
    from apps.core.services import access
    models = {'contact', 'email', 'phone', 'action', 'customer'}
    bundle = json.loads((Path(__file__).resolve().parents[1] / 'settings-bundle.json').read_text())
    for row in bundle['settings']:
        if row.get('purpose') == 'wc:model' and row.get('parent_model') in models:
            setting = Setting.objects.get(purpose='wc:model', parent_model=row['parent_model'])
            Setting.objects.filter(pk=setting.pk).update(config={**(setting.config or {}), 'access': row['config']['access']})
            models.discard(row['parent_model'])
    assert not models, models
    access.clear_cache()
    yield
    access.clear_cache()


def _seen_by_sales(rows):
    """{key: is it served}. A hidden record answers 200 with record null, so the status says nothing."""
    sales = _as(_person('sales'))
    return {key: (sales.get(f'/wcapi/{key}/{pk}/').json()['data']['record'] or {}).get('id') == pk for key, pk in rows.items()}


def test_a_web_inquirys_contact_email_phone_and_action_are_seen_by_sales(shipped_roles):
    from apps.core.views.inquiry_view import SALT
    token = signing.dumps({'site': 'none', 'email': 'visitor@example.com', 'topic': 'Demo', 'role': '', 'page': ''}, salt=SALT)
    sent = APIClient().post(f'/wcapi/_inquiry/?t={token}', {
        'name': 'Vera Visitor', 'company': 'Visitor Co', 'phone': '555-0142', 'message': 'Please call.'}, format='json')
    assert sent.status_code == 200, sent.content
    contact = Contact.objects.get(email='visitor@example.com')
    action = Action.objects.get(config__inquiry__contact_id=contact.pk)
    assert _seen_by_sales({'contact': contact.pk, 'email': contact.email_id, 'phone': contact.phone_id,
                           'action': action.pk}) == {'contact': True, 'email': True, 'phone': True, 'action': True}


def test_a_registrations_contact_email_and_customer_are_seen_by_sales_and_its_connection_is_not(shipped_roles):
    from apps.core.views import register_installation_view as view
    with mock.patch.object(view, 'IS_HQ', True):
        sent = APIClient().post('/wcapi/register-installation/', json.dumps({
            'installation_id': str(uuid.uuid4()), 'company': {'name': 'Install Co'},
            'contact': {'name_first': 'Ina', 'name_last': 'Staller', 'email': 'ina@example.com'}}),
            content_type='application/json')
    assert sent.status_code == 201, sent.content
    contact = Contact.objects.get(ida__startswith='wchq-', name_first='Ina')
    email = Email.objects.get(contact=contact)
    customer = OrgBase.objects.get(ida__startswith='wchq-cust-')
    assert _seen_by_sales({'contact': contact.pk, 'email': email.pk, 'customer': customer.pk}) == {
        'contact': True, 'email': True, 'customer': True}
    # It holds the installation's token.
    assert Connection.objects.get(type='wchq-installation').security_level == 0


@pytest.mark.parametrize('Model, values', [(Email, {'email': 'a@example.com'}), (Phone, {'number': '555-0143'}),
                                           (Address, {'address1': '1 Main St'}), (Domain, {'path': 'a.example.com'})])
def test_each_new_communication_record_is_as_visible_as_its_contact(Model, values):
    person = Contact.objects.create(name_first='P', security_level=1)
    row = Model.objects.create(contact=person, **values)
    assert row.security_level == 1
    assert Model.objects.create(contact=person, security_level=3, **values).security_level == 3
    assert Model.objects.create(**values).security_level == 0
    row.security_level = 0                              # hidden by hand: a later save leaves it hidden
    row.save()
    assert Model.objects.get(pk=row.pk).security_level == 0
