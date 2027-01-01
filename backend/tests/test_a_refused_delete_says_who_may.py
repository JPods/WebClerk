"""A role that may not delete is told who may, and what it can do itself (browser pass m21, defect 9).

The steps: accounting, on the invoice list, clicks a void invoice and presses Del Sel; sales the same on a canceled
order; accounting on a payment. Each was answered "Your role may not delete invoice records." and no more. As
installed, deleting is the superuser's and the admin's (access.DELETE_ROLES; Bill, 2026-11-28: "delete: admin and
superuser only, anyone may set status `delete` to flag"), so the answer now says so and names the flag, and the flag
is checked here on every kind of document for the roles that are told of it.
"""
import pytest
from django.apps import apps

from apps.core.services import access
from apps.orgs.models import OrgBase
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db
DOCUMENTS = ('quote', 'order', 'invoice', 'purchase', 'receipt', 'cash', 'workorder', 'requisition')
SAYS = ('Your role may not delete {kind} records: a person whose role is admin or superuser can. To have this one '
        'deleted, set its status to delete and save: that flags it for them')


def _make(kind, status):
    model = apps.get_model('transactions', kind)
    fields = {f.name for f in model._meta.concrete_fields}
    more = {}
    if 'customer' in fields:
        more['customer_id'] = OrgBase.objects.create(company='ZZ M24 Deleting', org_type='customer', is_active=True,
                                                     security_level=1).pk
    document = model.objects.create(security_level=1, **more)
    model.objects.filter(pk=document.pk).update(status=status)
    return model, document


def _flag(client, kind, document):
    version = type(document).objects.values_list('version', flat=True).get(pk=document.pk)
    return client.put(f'/wcapi/{kind}/{document.pk}/', {'version': version, 'status': access.DELETE_FLAG}, format='json')


def test_the_roles_that_delete_are_one_named_list(shipped_access):  # noqa: F811
    assert access.DELETE_ROLES == ('superuser', 'admin')
    for kind in DOCUMENTS:                                # as installed, on every kind of document
        assert set(access.who_deletes(kind)) == set(access.DELETE_ROLES), kind


@pytest.mark.parametrize('role, kind, status', [
    ('accounting', 'invoice', 'void'), ('sales', 'order', 'canceled'), ('accounting', 'cash', 'planned')])
def test_the_refusal_names_who_deletes_and_the_flag(shipped_access, role, kind, status):  # noqa: F811
    model, document = _make(kind, status)
    _person, client = login(role)

    refused = client.delete(f'/wcapi/{kind}/{document.pk}/')

    assert refused.status_code == 403 and refused.json()['error']['code'] == 'delete_not_permitted'
    assert refused.json()['message'].startswith(SAYS.format(kind=kind)), refused.json()['message']
    assert model.objects.filter(pk=document.pk).exists()
    flagged = _flag(client, kind, document)                # what the refusal tells them to do, on this very document
    assert flagged.status_code == 200, flagged.json().get('message')
    assert model.objects.values_list('status', flat=True).get(pk=document.pk) == 'delete'
    admin = login('admin')[1]
    assert admin.delete(f'/wcapi/{kind}/{document.pk}/').status_code == 200      # and the role it names does


def test_a_role_that_only_reads_is_not_told_of_a_flag_it_cannot_set(shipped_access):  # noqa: F811
    _model, document = _make('cash', 'planned')
    refused = login('warehouse')[1].delete(f'/wcapi/cash/{document.pk}/')         # Q822: warehouse reads payments
    assert refused.status_code == 403
    assert refused.json()['message'] == 'Your role may not delete cash records: a person whose role is admin or superuser can.'


#: As installed, among the two roles the report tried: the kinds a role does not change, so it is not told of the flag.
NOT_THEIRS_TO_CHANGE = set()


@pytest.mark.parametrize('kind', DOCUMENTS)
@pytest.mark.parametrize('role', ['accounting', 'sales'])
def test_the_flag_the_refusal_names_can_be_set(shipped_access, chart_of_accounts, role, kind):  # noqa: F811
    """Status `delete` is taken from every role the refusal tells of it, on every kind of document."""
    model, document = _make(kind, 'planned')
    _person, client = login(role)
    refused = client.delete(f'/wcapi/{kind}/{document.pk}/')
    assert refused.status_code in (403, 404), refused.content
    told = 'set its status to delete' in (refused.json().get('message') or '')

    answer = _flag(client, kind, document)

    if told:
        assert answer.status_code == 200, (role, kind, answer.json().get('message'))
        assert model.objects.values_list('status', flat=True).get(pk=document.pk) == 'delete'
    else:                                                  # a role that does not change this kind is not told of it
        assert answer.status_code in (403, 404), (role, kind, answer.status_code)
    assert told is ((role, kind) not in NOT_THEIRS_TO_CHANGE), (role, kind, told)


@pytest.mark.parametrize('kind', DOCUMENTS)
@pytest.mark.parametrize('role', ['warehouse', 'production', 'rep', 'sales'])
def test_the_server_refuses_and_the_permissions_answer_says_so(shipped_access, role, kind):  # noqa: F811
    """The screens offer Delete by the permissions answer (live test 2026-12-31: a list's form offered it to all)."""
    model, document = _make(kind, 'planned')
    client = login(role)[1]
    refused = client.delete(f'/wcapi/{kind}/{document.pk}/')
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'delete_not_permitted'
    assert model.objects.filter(pk=document.pk).exists()
    assert client.get('/wcapi/_permissions/').json()['data']['models'][kind]['delete'] is False
