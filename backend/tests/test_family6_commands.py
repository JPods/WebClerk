"""Family 6 (the lead, 2026-11-30): action~fulfill counts against a backorder; vendor~score keeps a
vendor's scorecard. Both fire their hooks and write the Log."""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.action import Action
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


def _client(role='admin', **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _hooks(model, verb):
    from apps.core.services.behaviours import behaviour_for
    cls = type(behaviour_for(model))
    return mock.patch.object(cls, f'before_{verb}', create=True), mock.patch.object(cls, f'after_{verb}', create=True)


@pytest.fixture
def backorder():
    return Action.objects.create(project_ida='backorders', status='open', action={'en': 'Backorder: 5'}, security_level=1,
                                 metadata={'order_line_id': 77, 'qty_backordered': 5, 'qty_fulfilled': 0})


def test_fulfill_counts_and_completes_at_zero_through_the_door(backorder):
    client = _client()
    b, a = _hooks('action', 'fulfill')
    with b as before, a as after:
        r = client.post(f'/wcapi/action/{backorder.pk}/fulfill/', {'qty': 3}, format='json')
    assert r.status_code == 200, r.content
    assert before.call_count == 1 and after.call_count == 1
    assert r.json()['data']['result']['qty_remaining'] == 2
    r = client.post(f'/wcapi/action/{backorder.pk}/fulfill/', {'qty': 2}, format='json')
    backorder.refresh_from_db()
    assert backorder.status == 'complete' and backorder.metadata['qty_fulfilled'] == 5
    assert Log.objects.filter(purpose='audit', model_name__iexact='action', record_id=backorder.pk).exists()


@pytest.mark.parametrize('qty,code', [(0, 'qty_required'), (-1, 'qty_required'), (6, 'over_fulfilled')])
def test_fulfill_refuses_a_bad_qty(backorder, qty, code):
    r = _client().post(f'/wcapi/action/{backorder.pk}/fulfill/', {'qty': qty}, format='json')
    assert code in str(r.content)
    backorder.refresh_from_db()
    assert backorder.metadata['qty_fulfilled'] == 0


def test_fulfill_refuses_an_action_that_is_not_a_backorder():
    a = Action.objects.create(status='open', action={'en': 'x'}, security_level=1)
    r = _client().post(f'/wcapi/action/{a.pk}/fulfill/', {'qty': 1}, format='json')
    assert r.status_code == 409 and 'not_a_backorder' in str(r.content)


@pytest.fixture
def vendor():
    from apps.orgs.models import Vendor
    return Vendor.objects.create(company='Score Co', security_level=1)


def test_score_keeps_the_scorecard_with_its_log_row(vendor):
    b, a = _hooks('vendor', 'score')
    with b as before, a as after:
        r = _client().post(f'/wcapi/vendor/{vendor.pk}/score/', {}, format='json')
    assert r.status_code == 200, r.content
    assert before.call_count == 1 and after.call_count == 1
    vendor.refresh_from_db()
    card = vendor.financial['vendor']['scorecard']
    assert 'overall_score' in card and card['period_days'] == 90
    row = Log.objects.get(purpose='audit', action='vendor~score', record_id=vendor.pk)
    assert row.config['details']['overall_score'] == card['overall_score']


def test_an_employee_who_only_sees_the_vendor_may_score_it(vendor):
    from tests.test_order_commands import _grant
    _grant('vendor', 'warehouse', {'view': ['id', 'company'], 'edit': [], 'scope': {}})
    assert _client('warehouse').post(f'/wcapi/vendor/{vendor.pk}/score/', {}, format='json').status_code == 200


@pytest.mark.parametrize('role,link', [('vendor', 'vendor_id'), ('customer', 'customer_id')])
def test_no_portal_login_scores_a_vendor(vendor, role, link):
    r = _client(role, **{link: vendor.pk}).post(f'/wcapi/vendor/{vendor.pk}/score/', {}, format='json')
    assert r.status_code in (403, 404)
    vendor.refresh_from_db()
    assert not ((vendor.financial or {}).get('vendor') or {}).get('scorecard')


def test_no_save_writes_a_score(vendor):
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    admin = Contact.objects.create(email='score-saver@example.com', role='admin')
    save_record(Actor(user=admin, kind='user'), {'financial': {'vendor': {'scorecard': {'overall_score': 100}}}},
                model_key='vendor', record_id=vendor.pk, expected_version=vendor.version)
    vendor.refresh_from_db()
    assert not ((vendor.financial or {}).get('vendor') or {}).get('scorecard')


def test_the_manage_names_are_thin_callers(backorder, vendor):
    client = _client()
    r = client.post('/wcapi/_manage/', {'action': 'fulfill_backorder', 'params': {'action_id': backorder.pk, 'qty_fulfilled': 1}},
                    format='json')
    assert r.status_code == 200, r.content
    r = client.post('/wcapi/_manage/', {'action': 'update_vendor_scorecard', 'params': {'vendor_id': vendor.pk}}, format='json')
    assert r.status_code == 200, r.content
