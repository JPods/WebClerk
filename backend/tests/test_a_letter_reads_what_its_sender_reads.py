"""An emailed letter's {{field}} placeholders read what the sender reads on the record, and nothing
else (S2-102; Q627, Bill 2026-12-25: "Cut to token fill"). They read and never call (S2-101)."""
import json
import secrets
from pathlib import Path

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.core.services import access
from apps.core.views import manage_view
from apps.docs.models import Document
from apps.orgs.models import Customer
from apps.transactions.models import Order

pytestmark = pytest.mark.django_db
TESTER = 'tester@example.com'
#: The access a new installation is given.
SHIPPED = {s['parent_model']: s['config']['access']
           for s in json.loads((Path(__file__).resolve().parents[1] / 'init-bundle.json').read_text())['settings']
           if s.get('purpose') == 'wc:model' and s.get('parent_model') in ('order', 'contact', 'customer', 'document')}


@pytest.fixture(autouse=True)
def _shipped_access():
    for model in SHIPPED:
        setting = Setting.objects.get(purpose='wc:model', parent_model=model, is_active=True)
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': SHIPPED[model]})
    access.clear_cache()
    mail.outbox.clear()


@pytest.fixture
def order():
    customer = Customer.objects.create(company='Acme', security_level=1)
    buyer = Contact.objects.create(email='buyer@example.com', name_first='Bea', customer_id=customer.pk, security_level=1)
    buyer.set_password(secrets.token_urlsafe(16))
    buyer.save()
    return Order.objects.create(customer=customer, contact=buyer, purpose='Two benches', security_level=1)


def _send(role, order, body, model='order', pk=None, **params):
    boss = role == 'superuser'                              # a flag on a login, not a role a contact is given
    sender = Contact.objects.create(email=f'{role}-{secrets.token_hex(3)}@example.com', role='admin' if boss else role,
                                    is_staff=True, is_superuser=boss, prefs={'demo_email': TESTER})
    letter = Document.objects.create(name='News', target_model='letter', body=body, security_level=1,
                                     config={'subject': 'About {{purpose}}'} if model == 'order' else {})
    client = APIClient()
    client.force_authenticate(user=sender)
    return client.post('/wcapi/_manage/', {'action': 'send_email', 'params': {
        'template_id': letter.pk, 'record_model': model, 'record_id': pk or order.pk, 'to_email': TESTER, **params}},
        format='json')


def test_a_letter_is_filled_and_sent(order):
    answer = _send('sales', order, '<p>{{contact.name_first}} of {{customer.company}}: {{purpose}}{{attention}}</p>')
    assert answer.status_code == 200 and answer.json()['data']['sent'] is True, answer.content
    [sent] = mail.outbox
    assert 'Two benches' in sent.subject and 'Bea of Acme: Two benches' in sent.body


@pytest.mark.parametrize('role', ['superuser', 'admin', 'sales', 'warehouse'])
def test_no_role_is_sent_a_password_hash(role, order):
    stored = Contact.objects.values_list('password', flat=True).get(pk=order.contact_id)
    assert stored
    for body, model, pk in (('{{contact.password}}', 'order', order.pk), ('{{password}}', 'contact', order.contact_id)):
        answer = _send(role, order, body, model, pk)
        assert answer.status_code == 400 and 'placeholder_not_readable' in str(answer.content), answer.content
        assert stored not in str(answer.content)
    assert mail.outbox == []


@pytest.mark.parametrize('body', ['{{save}}', '{{_state}}', '{{customer._meta}}', '{{contact.delete}}', '{{totals}}',
                                  '{{no_such_field}}', '{{record.purpose}}', '{{ }}', '{{contact.customer.company}}'])
def test_a_placeholder_that_is_not_a_field_refuses_the_letter_and_calls_nothing(body, order):
    answer = _send('admin', order, body)
    assert answer.status_code == 400 and 'placeholder_not_readable' in str(answer.content), answer.content
    assert mail.outbox == [] and Contact.objects.filter(pk=order.contact_id).exists()


def test_a_leaf_the_role_does_not_view_is_named_and_nothing_is_sent(order):
    setting = Setting.objects.get(purpose='wc:model', parent_model='order', is_active=True)
    held = SHIPPED['order']
    held = {**held, 'roles': {**held['roles'], 'sales': {**held['roles']['sales'],
                                                         'view': ['id', 'purpose', 'contact', 'customer']}}}
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': held})
    access.clear_cache()
    answer = _send('sales', order, '{{purpose}} {{totals.margin}}')
    assert answer.status_code == 400 and '{{totals.margin}}' in answer.json()['message']
    assert '{{purpose}}' not in answer.json()['message'] and mail.outbox == []
    assert _send('admin', order, '{{purpose}} {{totals.margin}}').status_code == 200


def test_a_record_above_the_senders_level_is_not_found(order):
    Order.objects.filter(pk=order.pk).update(security_level=access.STAFF_LEVEL)
    answer = _send('sales', order, '{{purpose}}')
    assert answer.status_code == 404 and mail.outbox == []
    Order.objects.filter(pk=order.pk).update(security_level=1)
    Contact.objects.filter(pk=order.contact_id).update(security_level=access.STAFF_LEVEL)
    answer = _send('sales', order, '{{contact.name_first}}')            # nor is a party on it
    assert answer.status_code == 404 and mail.outbox == []


def test_a_letter_is_not_written_about_a_connection_or_a_setting(order):
    for model in ('connection', 'setting', 'log'):
        answer = _send('admin', order, '{{encryption}}', model, 1)
        assert answer.status_code == 400 and 'letter_model' in str(answer.content), answer.content


def test_the_other_merges_are_withdrawn():
    assert not {'merge_template', 'preview_merge', 'bulk_send'} & set(manage_view._ACTION_DISPATCH)
    from apps.communications.services import mail_merge
    assert not [name for name in ('merge_template', 'preview_merge', 'bulk_send') if hasattr(mail_merge, name)]
