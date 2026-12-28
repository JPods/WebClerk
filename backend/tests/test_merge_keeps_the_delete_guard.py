"""A merge deletes its losers through the delete door, as the person merging (review of fix/w9,
change 3). Before this merge_records called loser.delete() itself, so an admin removed the only
superuser of the installation by naming it a loser.

And a superuser's contact is deleted by a superuser only (the same review, item 5)."""
import json
import uuid

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import record_dedup
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _journal_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(record_dedup, 'DEDUP_JOURNAL_DIR', tmp_path)
    return tmp_path


def _person(role, **fields):
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _boss():
    return _person('admin', is_superuser=True, is_staff=True)


def _merge(who, winner, *losers):
    return sign_in(APIClient(), who).post('/wcapi/_manage/', {
        'action': 'merge_records',
        'params': {'model': 'contact', 'winner_id': winner.pk, 'loser_ids': [c.pk for c in losers]}}, format='json')


def test_a_merge_does_not_delete_the_last_superuser(_journal_in_tmp):
    boss, admin = _boss(), _person('admin')
    pat = _person('admin', is_superuser=True, is_staff=True, is_active=False)      # no access of theirs differs
    for who in (admin, boss):
        answer = _merge(who, pat, boss)
        assert answer.status_code == 409 and 'last_superuser' in str(answer.content), answer.content
        assert Contact.objects.filter(pk=boss.pk, is_superuser=True, is_active=True).exists()
    said = [json.loads(line)['action'] for f in _journal_in_tmp.iterdir() for line in f.read_text().splitlines()]
    assert said.count('merge_refused') == 2


def test_an_admin_merges_away_no_superuser_and_a_refusal_merges_nothing():
    boss, second, admin = _boss(), _boss(), _person('admin')
    pat, sam = _boss(), _person('admin', is_superuser=True, is_staff=True, title='Buyer')
    answer = _merge(admin, pat, sam, second)
    assert answer.status_code == 403 and 'superuser_only' in str(answer.content), answer.content
    assert Contact.objects.filter(pk__in=[sam.pk, second.pk]).count() == 2
    pat.refresh_from_db()
    assert not pat.title and not (pat.config or {}).get('merged_records')
    assert boss.is_superuser


def test_a_superuser_merges_a_superuser_who_is_not_the_last_and_an_admin_merges_the_rest():
    boss, second, admin = _boss(), _boss(), _person('admin')
    pat, sam = _person('sales'), _person('sales', title='Buyer')
    merged = _merge(admin, pat, sam)
    assert merged.status_code == 200 and merged.json()['data']['merged'] == 1, merged.content
    pat.refresh_from_db()
    assert not Contact.objects.filter(pk=sam.pk).exists()
    assert pat.title == 'Buyer' and pat.config['merged_records'][0]['id'] == sam.pk
    refused = _merge(boss, pat, second)                      # sales and superuser: a person settles which
    assert refused.status_code == 409 and 'is_superuser' in str(refused.content), refused.content
    assert _merge(boss, boss, second).status_code == 200
    assert not Contact.objects.filter(pk=second.pk).exists() and Contact.objects.filter(pk=boss.pk).exists()


def test_a_superusers_contact_is_deleted_by_a_superuser_only():
    boss, second, admin = _boss(), _boss(), _person('admin')
    refused = sign_in(APIClient(), admin).delete(f'/wcapi/contact/{second.pk}/')
    assert refused.status_code == 403 and 'superuser_only' in str(refused.content), refused.content
    assert Contact.objects.filter(pk=second.pk).exists()
    assert sign_in(APIClient(), boss).delete(f'/wcapi/contact/{second.pk}/').status_code == 200
    assert not Contact.objects.filter(pk=second.pk).exists()


def test_dedup_removes_no_superusers_contact():
    from apps.ai_assistant.services.dedup import _superusers_stay
    from apps.orgs.models import Customer
    boss, pat = _boss(), _person('sales')
    assert _superusers_stay(Contact, [pat.pk]) is None
    assert f'#{boss.pk}' in _superusers_stay(Contact, [pat.pk, boss.pk])['error']
    assert _superusers_stay(Customer, [boss.pk]) is None        # another model's ids are not contacts


def test_a_merge_gives_nobody_a_login_address():
    """Re-review, change B: a superuser's contact with no address took the loser's as its login. No
    contact does now, whoever merges."""
    boss, admin = _boss(), _person('admin')
    bare = Contact.objects.create(email=None, role='admin', is_superuser=True, is_staff=True, name_first='Bo')
    sam = _person('admin', is_superuser=True, is_staff=True)
    for who in (admin, boss):
        answer = _merge(who, bare, sam)
        assert answer.status_code == 409 and 'merge_access_differs' in str(answer.content), answer.content
        assert Contact.objects.values_list('email', flat=True).get(pk=bare.pk) is None
        assert Contact.objects.filter(pk=sam.pk).exists()             # nothing merged, nothing deleted


def test_a_merge_copies_no_role():
    admin = _person('admin')
    blank = Contact.objects.create(email=f'blank-{uuid.uuid4().hex[:8]}@example.com', role='', name_first='Al')
    loser = _person('admin', title='Buyer')
    refused = _merge(admin, blank, loser)
    assert refused.status_code == 409 and 'role' in str(refused.content), refused.content
    blank.refresh_from_db()
    assert blank.role == '' and not blank.title
