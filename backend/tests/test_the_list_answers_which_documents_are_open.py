"""The portal's Open Orders and Open POs are counted by the server, with the rule every other figure of open documents has
(Bill, Q833): the list takes ?open_documents=true and the browser holds no rule."""
import json
from pathlib import Path

import pytest
from rest_framework.test import APIClient

from apps.core.models import Setting
from apps.core.services import definition
from apps.orgs.models import OrgBase
from apps.transactions.models import Order, Purchase

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[1]
OPEN = (None, '', 'new', 'open', 'planned', 'on-hold', 'a word of our own')
ENDED = ('complete', 'closed', 'canceled', 'void', 'delete', 'rejected')


@pytest.fixture
def shipped():
    """The order and purchase definitions as they ship."""
    for row in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']:
        if row.get('purpose') == 'wc:model' and row.get('parent_model') in ('order', 'purchase'):
            Setting.objects.filter(purpose='wc:model', parent_model=row['parent_model']).delete()
            made = Setting(name=row['name'], purpose='wc:model', parent_model=row['parent_model'], scope='system', config=row['config'])
            made._setting_create_authorized = True
            made.save()
    definition.clear()
    yield
    definition.clear()


def _login(django_user_model, role, **org):
    user = django_user_model.objects.create_user(email=f'{role}@example.com', password=None, role=role, name_first='P', name_last='Q', **org)
    api = APIClient()
    api.force_authenticate(user)
    return api


@pytest.mark.parametrize('role, model_key, model', [('rep', 'order', Order), ('vendor', 'purchase', Purchase)])
def test_a_person_outside_counts_their_own_open_documents(shipped, django_user_model, role, model_key, model):
    org, other = (OrgBase.objects.create(company=name, org_type=role) for name in ('Mine', 'Theirs'))
    for owner in (org, other):
        for status in (*OPEN, *ENDED):
            row = model.objects.create(security_level=1, **{f'{role}_id': owner.pk})
            model.objects.filter(pk=row.pk).update(status=status)
    api = _login(django_user_model, role, **{role: org})
    asked = lambda query: api.get(f'/wcapi/{model_key}/?limit=1{query}', HTTP_HOST='localhost').json()      # noqa: E731
    total = lambda body: body['total'] if 'total' in body else body['data']['total']                        # noqa: E731
    assert total(asked('')) == len(OPEN) + len(ENDED)
    assert total(asked('&open_documents=true')) == len(OPEN)


@pytest.mark.parametrize('asked, code', [('order/?open_documents=false', 'refused_filter'), ('order/?open_documents=', 'refused_filter'),
                                         ('order/?exclude__open_documents=true', 'unknown_filter'), ('customer/?open_documents=true', 'unknown_filter')])
def test_any_other_use_of_the_word_is_refused(django_user_model, asked, code):
    api = APIClient()
    api.force_authenticate(django_user_model.objects.create_superuser(email='a@example.com', password=None, name_first='A', name_last='B', username=''))
    refused = api.get(f'/wcapi/{asked}', HTTP_HOST='localhost')
    assert refused.status_code == 400 and refused.json()['error']['code'] == code, refused.content
