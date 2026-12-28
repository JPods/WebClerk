"""seed_demo_documents gives demo customers real documents (Bill approved, 2026-11-29)."""
import base64
from io import StringIO
from unittest import mock

import pytest
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.docs.models import Document
from apps.docs.services import document_sanitizer as san

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo(tmp_path, settings, demo_data):
    settings.DATA_DIR = tmp_path
    from apps.core.models import Action, Setting
    from apps.orgs.models import Customer
    from apps.transactions.models import Invoice
    from tests.test_customer_documents import _portal_blocks
    _portal_blocks()
    # The company profile in the shape wc_demo stores it (structured address, SMTP block at email):
    # the renderer crashed on that shape when the profile was a flat dict here.
    from tests.test_render_company_profile_shape import STORED
    profile, _ = Setting.objects.get_or_create(purpose='wc:company_profile', defaults={'name': 'Company Profile'})
    profile.name, profile.config, profile.is_active = 'Company Profile', {**(profile.config or {}), **STORED}, True
    profile.save()
    Contact.objects.create(email='sysadmin@example.com', role='admin', name_first='Sys')
    ours, theirs = Customer.objects.create(company='Demo One'), Customer.objects.create(company='Demo Two')
    inv_ours = Invoice.objects.create(customer_id=ours.pk, security_level=1)
    inv_theirs = Invoice.objects.create(customer_id=theirs.pk, security_level=1)
    Action.objects.create(action={'en': 'broken'}, refs={'links': {'customer': [{'id': ours.pk}]}}, security_level=1)
    with mock.patch.object(san, 'clamav_scan', return_value=('clean', [])):
        yield ours, theirs, inv_ours, inv_theirs


@pytest.fixture(autouse=True)
def _backup(backup_file, monkeypatch):
    monkeypatch.setitem(globals(), 'BACKUP', backup_file)


def _run(*args):
    if '--apply' in args:
        args = (*args, '--backup', BACKUP)         # noqa: F821  _backup sets it
    out = StringIO()
    call_command('seed_demo_documents', *args, stdout=out)
    return out.getvalue()


def _customer_client(customer):
    user = Contact.objects.create(email=f'c-{customer.pk}@example.com', role='customer', customer_id=customer.pk)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def test_live_data_is_refused(settings):
    settings.DATA_SET_KIND = 'live'
    with pytest.raises(CommandError, match='demo or training'):
        _run()


def test_the_report_adds_nothing(demo):
    out = _run()
    assert 'Would add' in out and not Document.objects.filter(purpose='demo-seed').exists()


def test_a_customer_lists_and_downloads_its_own_invoice_pdf_and_not_anothers(demo):
    ours, theirs, inv_ours, inv_theirs = demo
    _run('--apply')
    # Every document waits for Athena (Bill, 2026-11-29): her pass clears the seeded files.
    from django.conf import settings
    from apps.docs.services import athena_pass
    settings.ATHENA_WC_EMAIL = 'athena@seed-test.internal'
    Contact.objects.create(email='athena@seed-test.internal', role='agent', config={'agent': {'key': 'athena'}})
    athena_pass.run()
    mine = Document.objects.get(purpose='demo-seed', target_model='invoice', record_id=inv_ours.pk)
    other = Document.objects.get(purpose='demo-seed', target_model='invoice', record_id=inv_theirs.pk)
    assert mine.config['quarantine']['status'] == 'cleared' and (mine.confidential, mine.security_level) == ('public', 1)
    client = _customer_client(ours)
    body = client.get('/wcapi/document/', {'target_model': 'invoice', 'record_id': inv_ours.pk}).json()
    data = body.get('data', body)
    rows = (data.get('results') or data.get('records') or []) if isinstance(data, dict) else data
    assert mine.pk in {r['id'] for r in rows}
    response = client.get(f'/wcapi/document/{mine.pk}/download/')
    assert response.status_code == 200
    content = b''.join(response.streaming_content) if hasattr(response, 'streaming_content') else response.content
    assert content.startswith(b'%PDF')
    assert client.get(f'/wcapi/document/{other.pk}/download/').status_code == 404


def test_agreement_and_photo_and_a_second_run_adds_nothing(demo):
    ours = demo[0]
    _run('--apply')
    assert Document.objects.filter(purpose='demo-seed', target_model='customer', record_id=ours.pk).exists()
    photo = Document.objects.get(purpose='demo-seed', target_model='action')
    assert photo.mime_type == 'image/png'
    count = Document.objects.filter(purpose='demo-seed').count()
    out = _run('--apply')
    assert Document.objects.filter(purpose='demo-seed').count() == count and 'Nothing to add' in out


def test_remove_takes_out_only_its_own(demo):
    _run('--apply')
    keep = Document.objects.create(name='not seeded', purpose='attachment')
    _run('--remove', '--apply')
    assert not Document.objects.filter(purpose='demo-seed').exists()
    assert Document.objects.filter(pk=keep.pk).exists()
