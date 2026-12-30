"""A send by hand that fails waits on the sender's unsent list (browser pass m21, defect 21; Bill, Q836).

Walk-through M4: with no mail Connection, accounting made an invoice, chose its contact, released it and chose Email
Invoice to Customer from the invoice list. The answer was right and the log said mail_failed, yet the person's list
stayed empty and no "Unsent email" button appeared.

The cause was in the server log of that walk: the list page had found the invoice by a search, and the browser's
"log this search" request (manage action log_user_search) was answered 1 ms after the send's. Both write the person's
contact.metadata. The search log read the whole object before the failed email was put on the list, and wrote the
whole object back after: the list as it had read it, empty. The steps here are those, through the /wcapi/ door, signed
in by token as accounting with the access a new company is shipped, each request committing as a real one does; the
last test makes the two requests overlap as they did.
"""
import threading

import pytest
from django.core import mail
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.orgs.models import Customer
from apps.transactions.models import Invoice
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def no_mail_connection(settings):
    """The release's own mail backend with no Connection in use: the failing stand-in (common/mail_backend.py)."""
    settings.EMAIL_BACKEND = 'common.mail_backend.ConnectionEmailBackend'
    mail.outbox = []


def _signed_in(role):
    """Signed in as the browser is: by the token /wcapi/login/ gives, sent on each request."""
    person, _forced = login(role, is_employee=True)
    word = get_random_string(20)
    person.set_password(word)
    person.save()
    client = APIClient()
    answer = client.post('/wcapi/login/', {'email': person.email, 'password': word}, format='json')
    assert answer.status_code == 200, answer.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {answer.json()['data']['access']}")
    return person, client


def _released_invoice():
    buyer = Contact.objects.create(email='buyer@customer.test', name_first='Real', name_last='Buyer', security_level=1)
    invoice = Invoice.objects.create(customer=Customer.objects.create(company='ZZ M24 Buyer', security_level=1),
                                     contact_id=buyer.pk, security_level=1)
    Invoice.objects.filter(pk=invoice.pk).update(status='released')
    return invoice


def _email_from_the_list(client, invoice):
    return client.post('/wcapi/_manage/', {'action': 'email_documents', 'params': {'model': 'invoice', 'ids': [invoice.pk]}},
                       format='json')


def _list(client, person):
    answer = client.post(f'/wcapi/contact/{person.pk}/unsent_emails/', {}, format='json')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['result']['emails']


def test_it_waits_on_the_persons_list_and_the_answer_tells_the_screen(shipped_access, chart_of_accounts, no_mail_connection):  # noqa: F811
    person, client = _signed_in('accounting')
    invoice = _released_invoice()
    assert _list(client, person) == []

    answer = _email_from_the_list(client, invoice)

    assert answer.status_code == 200, answer.content
    row, = answer.json()['data']['refused']
    assert 'This WebClerk has no mail Connection it can use' in row['message']
    waiting = _list(client, person)
    assert [(e['model'], e['id'], e['why']) for e in waiting] == [('invoice', invoice.pk, 'mail_failed')]
    assert 'kept_to_send' in answer.headers.get('X-WC-Email-Not-Sent', '')      # the top bar reads the list on this


def test_on_demo_data_too(shipped_access, chart_of_accounts, no_mail_connection, demo_data):  # noqa: F811
    person, client = _signed_in('accounting')
    Contact.objects.filter(pk=person.pk).update(prefs={'demo_email': 'me@my-own.test'})
    invoice = _released_invoice()
    _email_from_the_list(client, invoice)
    assert [(e['model'], e['id']) for e in _list(client, person)] == [('invoice', invoice.pk)]


def test_a_search_logged_while_the_send_fails_does_not_take_it_off_the_list(shipped_access, chart_of_accounts,  # noqa: F811
                                                                           no_mail_connection, monkeypatch):
    """The two requests of the walk, overlapped where they were: the search log has read the person's contact and has
    not yet written it when the send fails and is kept."""
    from django.db import connection
    from apps.ai_assistant.services import user_patterns
    person, client = _signed_in('accounting')
    invoice = _released_invoice()
    send = {}

    def the_send():
        try:
            send['answer'] = _email_from_the_list(client, invoice)
        finally:
            connection.close()                       # this thread's own database connection
    sending = threading.Thread(target=the_send)
    clock = user_patterns._now_ms

    def while_the_search_log_holds_what_it_read():
        if not sending.ident:                        # once: the first thing log_user_search does after its read
            sending.start()
            sending.join(timeout=3)                  # the send ends here, or waits here for the search log's write
        return clock()
    monkeypatch.setattr(user_patterns, '_now_ms', while_the_search_log_holds_what_it_read)

    logged = client.post('/wcapi/_manage/', {'action': 'log_user_search', 'params': {
        'model': 'invoice', 'search_term': str(invoice.ida or invoice.pk), 'result_count': 1}}, format='json')
    sending.join(timeout=20)

    assert logged.status_code == 200, logged.content
    assert not sending.is_alive() and send['answer'].status_code == 200
    assert 'This WebClerk has no mail Connection it can use' in send['answer'].json()['data']['refused'][0]['message']
    kept = Contact.objects.values_list('metadata', flat=True).get(pk=person.pk)
    assert [e['id'] for e in kept['unsent_emails']] == [invoice.pk]             # it waits on the list
    assert [e['model'] for e in kept['search_log']] == ['invoice']              # and the search is logged too
    assert [(e['model'], e['id']) for e in _list(client, person)] == [('invoice', invoice.pk)]
