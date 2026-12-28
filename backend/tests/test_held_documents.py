"""A document waiting for Athena's review: the record shows, the file does not (Bill, 2026-11-29).

"I think a customer should be able to see the record created for the document they sent, but not
see the actual document until Athena has cleared it. Same for everyone. They need to see they
were successful, but not be able to pull back a harmful document."

Paths that serve a document's bytes, each checked here: the download view, and the record API
(config.inline_content_b64 is the file itself, and was served to any role viewing config).
"""
import base64
import io
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document
from apps.docs.services import document_sanitizer as san

pytestmark = pytest.mark.django_db


def _png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (4, 4), 'red').save(out, format='PNG')
    return out.getvalue()


@pytest.fixture
def review_on(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    from apps.core.models import Setting
    from tests.test_customer_documents import _portal_blocks
    _portal_blocks()
    sec = Setting.objects.filter(purpose='wc:security').first() or Setting(purpose='wc:security', name='Security')
    sec._setting_create_authorized = True
    sec.is_active = True
    sec.save()
    with mock.patch.object(san, 'clamav_scan', return_value=('clean', [])):
        yield


@pytest.fixture
def ours():
    from apps.orgs.models import Customer
    return Customer.objects.create(company='Held Customer')


def _login(role, customer=None):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role,
                                  customer_id=getattr(customer, 'pk', None))
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _invoice(customer):
    from apps.transactions.models import Invoice
    return Invoice.objects.create(customer_id=customer.pk, security_level=1)


def _upload(client, parent):
    return client.post('/wcapi/upload/', {'file': SimpleUploadedFile('broken.png', _png(), content_type='image/png'),
                                          'target_model': parent._meta.model_name, 'parent_id': parent.pk},
                       format='multipart')


def _rows(client, **params):
    body = client.get('/wcapi/document/', {'limit': 50, **params}).json()
    data = body.get('data', body)
    return (data.get('results') or data.get('records') or []) if isinstance(data, dict) else data


def _bytes_of(response):
    return b''.join(response.streaming_content) if hasattr(response, 'streaming_content') else response.content


def test_the_uploader_is_told_it_was_received_and_is_waiting(review_on, ours):
    client = _login('customer', ours)
    response = _upload(client, _invoice(ours))
    assert response.status_code == 201, response.content
    body = response.json().get('data', response.json())
    assert body['review_state'] == 'waiting_for_review' and body['downloadable'] is False
    message = response.json()['message']          # the envelope carries it
    assert 'waiting for review' in message and 'once it is cleared' in message


def test_a_customer_lists_their_held_upload_with_its_state_and_gets_no_bytes(review_on, ours):
    client = _login('customer', ours)
    inv = _invoice(ours)
    doc_id = _upload(client, inv).json().get('data', {}).get('document_id') or \
        Document.objects.order_by('-pk').first().pk
    [row] = [r for r in _rows(client, target_model='invoice', record_id=inv.pk) if r['id'] == doc_id]
    assert row['review_state'] == 'waiting_for_review' and row['downloadable'] is False
    response = client.get(f'/wcapi/document/{doc_id}/download/')
    assert response.status_code == 403
    assert 'waiting for review' in response.json()['message'] and _png() not in _bytes_of(response)


def test_an_admin_gets_no_bytes_of_a_held_file_by_any_path(review_on, ours):
    admin = _login('admin')
    doc_id = _upload(admin, _invoice(ours)).json().get('data', {}).get('document_id')
    doc = Document.objects.get(pk=doc_id)
    stored = (doc.config or {}).get('inline_content_b64')
    download = admin.get(f'/wcapi/document/{doc_id}/download/')
    assert download.status_code == 403
    detail = admin.get(f'/wcapi/document/{doc_id}/').content
    listed = str(_rows(admin)).encode()
    for leak in (detail, listed):
        assert b'inline_content_b64' not in leak
        if stored:
            assert stored.encode() not in leak


def test_the_record_api_never_serves_a_documents_bytes_even_when_cleared(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    body = base64.b64encode(b'cleared bytes').decode('ascii')
    doc = Document.objects.create(name='c.txt', security_level=1, config={'inline_content_b64': body})
    admin = _login('admin')
    assert body.encode() not in admin.get(f'/wcapi/document/{doc.pk}/').content
    from tests.helpers.athena import athena_clears
    athena_clears()
    assert admin.get(f'/wcapi/document/{doc.pk}/download/').content == b'cleared bytes'


def test_there_is_no_switch_every_clean_upload_is_held_until_athena_clears_it(tmp_path, settings, ours):
    settings.DATA_DIR = tmp_path
    settings.ATHENA_WC_EMAIL = 'athena@held-test.internal'
    from tests.test_customer_documents import _portal_blocks
    from apps.docs.services import athena_pass, document_sanitizer
    _portal_blocks()
    assert not hasattr(document_sanitizer, 'athena_required_for_installation')
    with mock.patch.object(san, 'clamav_scan', return_value=('clean', [])):
        client = _login('customer', ours)
        body = _upload(client, _invoice(ours)).json().get('data', {})
    assert body['review_state'] == 'waiting_for_review' and body['downloadable'] is False
    Contact.objects.create(email='athena@held-test.internal', role='agent', config={'agent': {'key': 'athena'}})
    athena_pass.run()
    assert client.get(f"/wcapi/document/{body['document_id']}/download/").status_code == 200


def test_the_held_list_says_when_there_is_no_athena_login(review_on, ours):
    _upload(_login('customer', ours), _invoice(ours))
    data = _login('admin').post('/wcapi/_manage/', {'action': 'get_held_documents', 'params': {}},
                                format='json').json()['data']
    assert data['athena'] is False and 'no Athena login' in data['note']


def test_an_admin_lists_held_documents_and_why(review_on, ours):
    customer = _login('customer', ours)
    _upload(customer, _invoice(ours))
    response = _login('admin').post('/wcapi/_manage/', {'action': 'get_held_documents', 'params': {}}, format='json')
    assert response.status_code == 200, response.content
    [held] = response.json()['data']['results']
    assert held['review_state'] == 'waiting_for_review' and 'Athena' in held['why']
    assert held['parent'] == {'model': 'invoice', 'id': Document.objects.get(pk=held['id']).record_id}


@pytest.mark.parametrize('role', ['sales', 'support', 'customer'])
def test_only_an_admin_lists_held_documents(review_on, role):
    response = _login(role).post('/wcapi/_manage/', {'action': 'get_held_documents', 'params': {}}, format='json')
    assert response.status_code == 403


# ── A5: Alice's one Action, and the count on the page ────────────────────

def test_alice_keeps_one_action_with_the_waiting_count_and_closes_it_at_zero(review_on, ours, settings):
    from apps.core.models import Action
    from apps.docs.services import review_queue
    Contact.objects.create(email='queue-admin@example.com', role='admin', name_first='Ada')
    customer = _login('customer', ours)
    _upload(customer, _invoice(ours))               # the same bytes again reuse one document
    first = review_queue.tell_admin()
    action = Action.objects.get(pk=first)
    assert action.refs['alice']['waiting'] == 1 and action.purpose == review_queue.PURPOSE
    assert '1 document(s) wait' in action.description['en'] and 'no Athena login' in action.description['en']
    assert review_queue.tell_admin() == first                        # updated, not another
    settings.ATHENA_WC_EMAIL = 'athena@queue-test.internal'
    Contact.objects.create(email='athena@queue-test.internal', role='agent', config={'agent': {'key': 'athena'}})
    from apps.docs.services import athena_pass
    athena_pass.run()
    assert review_queue.tell_admin() is None
    assert Action.objects.get(pk=first).status == 'complete'
    assert Action.objects.filter(purpose=review_queue.PURPOSE).count() == 1


def test_the_held_page_carries_the_count(review_on, ours):
    _upload(_login('customer', ours), _invoice(ours))
    data = _login('admin').post('/wcapi/_manage/', {'action': 'get_held_documents', 'params': {}},
                                format='json').json()['data']
    assert data['queue']['waiting'] == 1 and data['queue']['oldest_hours'] is not None


# ── not accepted, and the attack rules (Bill approved R1 to R7, 2026-11-29) ──

def _refused(name, reason, *, uploader=None, status='rejected', mime='application/pdf', virus=None, at=None):
    import time
    now = at or int(time.time() * 1000)
    q = {'status': status, 'reason': reason, 'sanitized': status != 'failed', 'athena_cleared': False,
         'rejected_at': now if status == 'rejected' else None, 'uploaded_by': uploader}
    if virus:
        q['virus_scan'] = 'infected'
    return Document.objects.create(name=name, mime_type=mime, security_level=1, target_model='invoice', record_id=7,
                                   config={'quarantine': q})


def test_the_action_lists_what_was_not_accepted_until_it_is_deleted():
    from apps.core.models import Action
    from apps.docs.services import review_queue
    Contact.objects.create(email='na-admin@example.com', role='admin', name_first='Ada')
    doc = _refused('bad.pdf', 'the file says application/pdf but its bytes are not that', uploader=41)
    action = Action.objects.get(pk=review_queue.tell_admin())
    text = action.description['en']
    assert 'Not accepted (1)' in text and 'bad.pdf on invoice 7' in text and 'contact 41' in text and 'bytes are not that' in text
    doc.delete()
    assert review_queue.tell_admin() is None and Action.objects.get(pk=action.pk).status == 'complete'


@pytest.mark.parametrize('rule,kwargs', [
    ('R1', dict(reason='Win.Test.EICAR_HDB-1', status='failed', virus=True)),
    ('R2', dict(reason='the PDF hides active content in a compressed stream: /JavaScript')),
    ('R3', dict(reason='the file says application/pdf but its bytes are not that')),
    ('R4', dict(reason='the file is a Windows executable', status='failed')),
])
def test_one_document_fires_rules_one_to_four_and_marks_the_action_urgent(rule, kwargs):
    from apps.core.models import Action
    from apps.docs.services import review_queue
    Contact.objects.create(email='r-admin@example.com', role='admin', name_first='Ada')
    _refused('x.pdf', **kwargs)
    assert [s['rule'] for s in review_queue.attack_signs()] == [rule]
    action = Action.objects.get(pk=review_queue.tell_admin())
    assert action.priority == 1 and rule in action.action['en'] and review_queue.RULES[rule] in action.description['en']


def test_a_macro_file_under_a_plain_name_is_r3_and_under_its_own_name_is_not():
    from apps.docs.services import review_queue
    _refused('letter.docx', 'the Office file carries macros (vbaProject)')
    assert [s['rule'] for s in review_queue.attack_signs()] == ['R3']
    Document.objects.all().delete()
    _refused('budget.xlsm', 'the Office file carries macros (vbaProject)')
    assert review_queue.attack_signs() == []


def test_repeated_refusals_from_one_login_and_one_organization():
    from apps.orgs.models import Customer
    from apps.docs.services import review_queue
    org = Customer.objects.create(company='Noisy Co')
    a = Contact.objects.create(email='a@noisy.example', role='customer', customer_id=org.pk)
    b = Contact.objects.create(email='b@noisy.example', role='customer', customer_id=org.pk)
    for i in range(review_queue.ATTACK_THRESHOLDS['R5_refusals_per_login'] - 1):
        _refused(f'a{i}.pdf', 'too large', uploader=a.pk)
    assert review_queue.attack_signs() == []
    _refused('a-last.pdf', 'too large', uploader=a.pk)
    assert [s['rule'] for s in review_queue.attack_signs()] == ['R5']
    _refused('b1.pdf', 'too large', uploader=b.pk)
    _refused('b2.pdf', 'too large', uploader=b.pk)
    assert {s['rule'] for s in review_queue.attack_signs()} == {'R5', 'R6'}


def test_old_refusals_fall_outside_the_window():
    import time
    from apps.docs.services import review_queue
    old = int(time.time() * 1000) - (review_queue.ATTACK_THRESHOLDS['window_hours'] + 1) * 3_600_000
    for i in range(5):
        _refused(f'old{i}.pdf', 'too large', uploader=55, at=old)
    assert review_queue.attack_signs() == []


def test_a_changed_file_is_r7_and_a_key_rotation_is_not():
    import time
    from apps.docs.services import review_queue
    now = int(time.time() * 1000)
    swapped = Document.objects.create(name='s.pdf', security_level=1, config={'quarantine': {
        'status': 'cleared', 'athena_cleared': True, 'stamp': {'sig': 'x'},
        'stamp_failures': [{'code': 'bytes_changed', 'at': now}]}})
    assert [s['rule'] for s in review_queue.attack_signs()] == ['R7']
    swapped.delete()
    for i in range(4):          # every stamp failed at once: a SECRET_KEY rotation, not an attack
        Document.objects.create(name=f'k{i}.pdf', security_level=1, config={'quarantine': {
            'status': 'sanitized', 'stamp_failures': [{'code': 'bad_signature', 'at': now}]}})
    assert review_queue.attack_signs() == []



def test_an_upload_records_who_sent_it(review_on, ours):
    client = _login('customer', ours)
    doc_id = _upload(client, _invoice(ours)).json().get('data', {}).get('document_id')
    doc = Document.objects.get(pk=doc_id)
    assert doc.config['quarantine']['uploaded_by'] == Contact.objects.get(email__startswith='customer-').pk
