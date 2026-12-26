"""Logins for the tests of what a command lets each role do and see.

``shipped_access`` gives the test database the access lists a new company is shipped
(init-bundle.json), so a rep, an agent or a sales login here is held to what it is held to on a
real installation. The test database otherwise starts with admin, agent and the portal only.
"""
import json
from pathlib import Path

import pytest
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

BUNDLE = Path(__file__).resolve().parents[1] / 'init-bundle.json'


@pytest.fixture
def shipped_access(db):
    from apps.core.models import Setting
    from apps.core.services import access
    shipped = {s['parent_model']: s['config']['access']
               for s in json.loads(BUNDLE.read_text())['settings']
               if s.get('purpose') == 'wc:model' and isinstance((s.get('config') or {}).get('access'), dict)}
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=shipped):
        setting.config = {**(setting.config or {}), 'access': shipped[setting.parent_model]}
        setting.save()
    access.clear_cache()
    yield shipped
    access.clear_cache()


def login(role, **more):
    """A person with this role, and a client signed in as them."""
    from apps.core.models import Contact
    person = Contact.objects.create_user(
        email=f'{role}-{get_random_string(6).lower()}@example.com', password=get_random_string(20),
        role=role, name_first=role.title(), name_last='Tester', **more)
    client = APIClient()
    client.force_authenticate(user=person)
    return person, client


def rep_of(customer):
    """A rep login whose rep organization this customer is assigned to: their own customer."""
    from apps.orgs.models import OrgBase
    rep_org = OrgBase.objects.create(company='Rep Co', org_type='rep', is_active=True)
    type(customer).objects.filter(pk=customer.pk).update(rep_id=rep_org.pk)
    customer.refresh_from_db()
    return login('rep', rep=rep_org)


def run(client, model, pk, verb, body=None):
    return client.post(f'/wcapi/{model}/{pk}/{verb}/', body or {}, format='json')


def result(response):
    assert response.status_code == 200, response.content
    return response.json()['data']['result']
