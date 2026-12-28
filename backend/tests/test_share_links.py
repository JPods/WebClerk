"""A private link: one document, to a person without a login, until a day (Bill, 2026-12-17)."""
import logging
from datetime import date, timedelta

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.core.models import Contact, Log
from apps.docs.models import Document, ShareLink
from apps.docs.services import athena_pass, share_links
from apps.docs.views.upload_view import document_file

pytestmark = pytest.mark.django_db
ATHENA = 'athena@share-test.internal'


def _picture():
    from io import BytesIO
    from PIL import Image
    out = BytesIO()
    Image.new('RGB', (4, 4)).save(out, 'PNG')
    return out.getvalue()


#: As WebClerk stores it after the upload checks: re-encoded, so checking it again changes no byte.
PNG = _picture()
DOOR = '/wcapi/_shared/'


@pytest.fixture(autouse=True)
def _fresh_counts():
    cache.clear()
    yield
    cache.clear()


def _document(tmp_path, name='tender.png'):
    (tmp_path / 'quarantine').mkdir(exist_ok=True)
    (tmp_path / 'quarantine' / name).write_bytes(PNG)
    return Document.objects.create(name=name, mime_type='image/png', security_level=1,
                                   path={'storage': 'quarantine', 'key': f'quarantine/{name}'},
                                   config={'quarantine': {'status': 'sanitized', 'sanitized': True,
                                                          'athena_required': True, 'athena_cleared': False}})


@pytest.fixture
def held(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    settings.ATHENA_WC_EMAIL = ATHENA
    Contact.objects.create(email=ATHENA, role='agent', config={'agent': {'key': 'athena'}})
    return _document(tmp_path)


@pytest.fixture
def doc(held):
    athena_pass.run()
    held.refresh_from_db()
    assert held.downloadable
    return held


def _login(role='admin', **kw):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email=f'p{Contact.objects.count()}@example.com', role=role, **kw))
    return client


@pytest.fixture
def admin():
    return _login()


def _make(client, doc, **body):
    return client.post(f'/wcapi/document/{doc.pk}/share/',
                       {'for': 'ana@city.example', 'why': 'Tender 12', **body}, format='json')


def _token(client, doc, **body):
    response = _make(client, doc, **body)
    assert response.status_code == 200, response.content
    return response.json()['data']['result']['address'].split('#')[1]


def _open(token, ip='203.0.113.5'):
    return APIClient().post(DOOR, f'token={token}', content_type='application/x-www-form-urlencoded',
                            HTTP_X_FORWARDED_FOR=ip)


def _body(response):
    return b''.join(response.streaming_content) if response.streaming else response.content


def _is_gone(response):
    return response.status_code == 404 and b'This link is no longer available.' in response.content


def _downloads():
    return list(Log.objects.filter(purpose='document-download').order_by('pk'))


# ── the good path ────────────────────────────────────────────────────────

def test_a_person_without_a_login_opens_the_document(admin, doc):
    token = _token(admin, doc)
    response = _open(token)
    assert response.status_code == 200 and _body(response) == PNG
    link = ShareLink.objects.get()
    assert link.openings == 1 and link.dt_last_opened and link.document_id == doc.pk
    doc.refresh_from_db()
    assert doc.count_accessed == 1
    row = _downloads()[-1]
    assert row.action == 'downloaded' and row.user_id is None
    assert row.config['details']['link'] == link.pk and row.config['details']['when']
    assert '203.0.113.5' not in str(row.config)                      # no address kept, as for any download


def test_every_answer_is_uncached_unlisted_and_sends_no_referrer(admin, doc):
    for response in (APIClient().get(DOOR), _open(_token(admin, doc)), _open('nothing')):
        assert 'no-store' in response['Cache-Control'] and 'noindex' in response['X-Robots-Tag']
        assert response['X-Content-Type-Options'] == 'nosniff' and response['Referrer-Policy'] == 'no-referrer'


def test_the_first_address_is_a_page_that_counts_nothing(admin, doc):
    _token(admin, doc, max_openings=1)
    for accept in ('text/html', 'image/png', '*/*'):
        page = APIClient().get(DOOR, HTTP_ACCEPT=accept)
        assert page.status_code == 200 and page['Content-Type'].startswith('text/html')
        assert b'Open' in page.content and doc.name.encode() not in page.content
    assert APIClient().head(DOOR).status_code == 200
    assert ShareLink.objects.get().openings == 0 and not _downloads()


def test_the_address_names_no_document(admin, doc):
    address = _make(admin, doc).json()['data']['result']['address']
    before, token = address.split('#')
    assert before.endswith(DOOR) and len(token) >= 43 and doc.name not in address


# ── every refusal reads the same ─────────────────────────────────────────

def test_expired_cancelled_used_up_and_unknown_read_the_same(admin, doc):
    expired, cancelled, used = _token(admin, doc), _token(admin, doc), _token(admin, doc, max_openings=1)
    first, second, _third = ShareLink.objects.order_by('pk')
    ShareLink.objects.filter(pk=first.pk).update(dt_expires=share_links._now_ms() - 1)
    assert admin.post(f'/wcapi/document/{doc.pk}/unshare/', {'link_id': second.pk}, format='json').status_code == 200
    assert _open(used).status_code == 200
    import re
    answers = [_open(t) for t in (expired, cancelled, used, 'x' * 43, '', 'y' * 5000)]
    assert all(_is_gone(r) for r in answers)
    assert len({re.sub(rb'nonce="[^"]+"', b'', r.content) for r in answers}) == 1
    codes = [r.config['details'].get('code') for r in _downloads() if r.action == 'refused']
    assert codes == ['link_expired', 'link_cancelled', 'link_used_up'] + ['link_unknown'] * 3


def test_a_document_held_after_the_link_was_made_is_not_served(admin, doc):
    token = _token(admin, doc)
    with open(document_file(doc), 'wb') as f:
        f.write(PNG + b'swapped')
    assert _is_gone(_open(token))                                     # the bytes are not what Athena cleared
    doc.refresh_from_db()
    assert not doc.downloadable                                       # and it went back to her queue
    assert _is_gone(_open(token))
    assert [r.config['details']['code'] for r in _downloads()] == ['stamp_bytes_changed', 'document_held']
    assert ShareLink.objects.get().openings == 0


def test_a_cancel_between_the_look_and_the_opening_wins(admin, doc, monkeypatch):
    token = _token(admin, doc)
    real = share_links.find

    def find_then_cancel(value):
        link = real(value)
        ShareLink.objects.update(dt_cancelled=1)
        return link
    monkeypatch.setattr(share_links, 'find', find_then_cancel)
    assert _is_gone(_open(token)) and ShareLink.objects.get().openings == 0


def test_a_link_stops_when_its_maker_is_made_inactive(doc):
    maker = Contact.objects.create(email='maker@example.com', role='admin')
    client = APIClient()
    client.force_authenticate(user=maker)
    token = _token(client, doc)
    Contact.objects.filter(pk=maker.pk).update(is_active=False)
    assert _is_gone(_open(token)) and ShareLink.objects.get().openings == 0
    assert _downloads()[-1].config['details']['code'] == 'link_maker_inactive'
    row = _login().post(f'/wcapi/document/{doc.pk}/shares/', {}, format='json').json()['data']['result']['links'][0]
    assert row['state'] == 'maker_inactive'
    Contact.objects.filter(pk=maker.pk).update(is_active=True)
    assert _open(token).status_code == 200


def test_a_link_stops_when_its_maker_is_deleted(admin, doc):
    token = _token(admin, doc)
    ShareLink.objects.update(made_by=0)                               # no such contact any more
    assert _is_gone(_open(token))


def test_deleting_the_document_ends_its_links(admin, doc):
    token = _token(admin, doc)
    assert admin.delete(f'/wcapi/document/{doc.pk}/').status_code == 200
    assert not ShareLink.objects.exists() and _is_gone(_open(token))


def test_guesses_are_slowed(doc):
    codes = [_open(f'guess{i}').status_code for i in range(32)]
    assert codes[:30] == [404] * 30 and codes[30:] == [429] * 2
    assert _open('another', ip='203.0.113.9').status_code == 404      # someone else is not stopped


# ── who may make one ─────────────────────────────────────────────────────

def test_a_held_document_gets_no_link(admin, held):
    response = _make(admin, held)
    assert response.status_code == 409 and not ShareLink.objects.exists()


def test_no_login_no_portal_login_and_no_agent_makes_a_link(doc):
    assert _make(APIClient(), doc).status_code == 401
    assert _make(_login('customer'), doc).status_code in (403, 404)
    assert _make(_login('agent'), doc).json()['error']['code'] == 'person_required'
    assert _make(_login('agent', is_superuser=True), doc).json()['error']['code'] == 'person_required'
    assert not ShareLink.objects.exists()


def _grant_sales(**block):
    from apps.core.models import Setting
    from apps.core.services import access
    setting = Setting.objects.get(purpose='wc:model', parent_model='document')
    config = dict(setting.config)
    config['access'] = {**config['access'], 'roles': {**config['access']['roles'], 'sales': {
        'view': ['id', 'name'], 'edit': ['name'], 'scope': {}, 'create': False, 'delete': False, **block}}}
    Setting.objects.filter(pk=setting.pk).update(config=config)
    access.clear_cache()


def test_a_person_who_cannot_see_the_document_neither_makes_lists_nor_cancels(admin, doc):
    from apps.core.services import access
    _make(admin, doc)
    link = ShareLink.objects.get()
    try:
        _grant_sales(scope={'name': 'something else'})
        sales = _login('sales')
        assert _make(sales, doc).status_code == 404
        assert sales.post(f'/wcapi/document/{doc.pk}/shares/', {}, format='json').status_code == 404
        assert sales.post(f'/wcapi/document/{doc.pk}/unshare/', {'link_id': link.pk}, format='json').status_code == 404
        _grant_sales(edit=[])                                          # sees it, may not edit it
        assert _make(sales, doc).json()['error']['code'] == 'edit_not_permitted'
        _grant_sales()
        assert _make(sales, doc).status_code == 200
    finally:
        access.clear_cache()
    link.refresh_from_db()
    assert not link.dt_cancelled


def test_a_link_is_cancelled_only_from_its_own_document(admin, doc, tmp_path):
    _make(admin, doc)
    other = _document(tmp_path, 'other.png')
    response = admin.post(f'/wcapi/document/{other.pk}/unshare/', {'link_id': ShareLink.objects.get().pk}, format='json')
    assert response.status_code == 404 and not ShareLink.objects.get().dt_cancelled


def test_wcapi_has_no_way_to_the_table(admin):
    for name in ('share_link', 'sharelink', 'document_share_link'):
        assert admin.get(f'/wcapi/{name}/').status_code in (400, 404)


# ── what is asked and kept ───────────────────────────────────────────────

def test_the_end_day_is_14_by_default_and_90_at_most(admin, doc):
    today = share_links._today()
    _make(admin, doc)
    assert ShareLink.objects.get().dt_expires == share_links._day_end(today + timedelta(days=14))
    assert _make(admin, doc, ends=(today + timedelta(days=90)).isoformat()).status_code == 200
    for bad in ((today + timedelta(days=91)).isoformat(), (today - timedelta(days=1)).isoformat(), 'never', 0):
        assert _make(admin, doc, ends=bad).status_code == 400, bad
    for body in ({'for': ' '}, {'why': ''}, {'max_openings': 0}, {'max_openings': 'two'}, {'max_openings': -1}):
        assert _make(admin, doc, **body).status_code == 400, body
    assert ShareLink.objects.count() == 2


def test_the_end_day_is_the_companys(monkeypatch):
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(share_links, '_zone', lambda: ZoneInfo('America/New_York'))
    ends = share_links._day_end(date(2027, 1, 5))
    assert datetime.fromtimestamp(ends / 1000, timezone.utc).isoformat() == '2027-01-06T04:59:00+00:00'


def test_the_list_says_who_for_whom_and_how_often_and_never_the_token(admin, doc):
    token = _token(admin, doc, max_openings=3)
    _open(token)
    response = admin.post(f'/wcapi/document/{doc.pk}/shares/', {}, format='json')
    out = response.json()['data']['result']
    row = out['links'][0]
    assert (row['for'], row['why'], row['state'], row['openings'], row['max_openings']) == (
        'ana@city.example', 'Tender 12', 'active', 1, 3)
    assert token not in response.content.decode() and share_links.token_hash(token) not in response.content.decode()
    today = share_links._today()
    assert out['ends'] == {'first': today.isoformat(), 'default': (today + timedelta(days=14)).isoformat(),
                           'last': (today + timedelta(days=90)).isoformat()}


def test_the_token_is_in_no_log_no_record_and_not_in_the_table(admin, doc, caplog):
    with caplog.at_level(logging.DEBUG):
        token = _token(admin, doc)
        _open(token)
        admin.post(f'/wcapi/document/{doc.pk}/unshare/', {'link_id': ShareLink.objects.get().pk}, format='json')
        _open(token)
    assert caplog.records and token not in caplog.text
    kept = [str(list(m.objects.values())) for m in (Log, ShareLink, Document)]
    assert all(token not in text for text in kept)
    doc.refresh_from_db()
    assert 'ana@city.example' in str(doc.comments['process'])
    assert [r.action for r in Log.objects.filter(purpose='document-share').order_by('pk')] == ['made', 'cancelled']


def test_a_crash_report_hides_the_token():
    from apps.docs.views.share_view import SharedDocumentView
    from django.test import RequestFactory
    request = RequestFactory().post(DOOR, {'token': 'abc'})
    SharedDocumentView.as_view()(request)
    assert request.sensitive_post_parameters == ('token',)


def test_an_address_only_this_computer_opens_is_said_so(admin, doc, settings):
    settings.PORTAL_URL = 'http://localhost:5173'
    assert 'PORTAL_URL' in _make(admin, doc).json()['data']['result']['note']
    settings.PORTAL_URL = 'https://name.example.fake/'
    out = _make(admin, doc).json()['data']['result']
    assert out['note'] == '' and out['address'].startswith('https://name.example.fake/wcapi/_shared/#')


def test_an_installed_document_layout_gains_the_tab_once():
    from importlib import import_module
    from django.apps import apps
    from apps.core.models import Setting
    setting = Setting.objects.get(purpose='wc:model', parent_model='document')
    config = {**(setting.config or {}), 'layout': {'form': {'default': {'sections': [
        {'type': 'tabs', 'tabs': [{'label': 'files', 'content': 'files'}]}]}}}}
    Setting.objects.filter(pk=setting.pk).update(config=config)
    add_tab = import_module('apps.docs.migrations.0011_share_link').add_tab
    add_tab(apps, None)
    add_tab(apps, None)
    setting.refresh_from_db()
    assert [t['content'] for t in setting.config['layout']['form']['default']['sections'][0]['tabs']] == ['files', 'share']
