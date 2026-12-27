"""Select lists support, they do not police (Bill, 2026-10-29): each model's lists live in its
definition; a person is asked before a new value joins a list, staff edit lists. Code writing
a value off the list is refused (Bill, 2026-11-04): a bug in the writer, not a new value."""
import pytest
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

from apps.core.models import Action, Setting
from apps.core.models.log import Log
from apps.core.services import access, select_lists
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from tests.conftest import make_setting

pytestmark = pytest.mark.django_db


@pytest.fixture
def action_lists():
    Setting.objects.filter(purpose='wc:model', parent_model='action').delete()
    allowed = access.default_access('action')
    allowed['roles']['sales'] = allowed['roles']['admin']       # these tests are of lists, not of fields
    make_setting(purpose='wc:model', parent_model='action', name='action', config={
        'access': allowed,
        'selectlists': {'purpose': [{'value': 'alice', 'label': 'Alice'}],
                        'kanban_column': [{'value': 'Backlog', 'label': 'Backlog'},
                                          {'value': 'Complete', 'label': 'Complete'}]}})
    access.clear_cache()


def _person(django_user_model, *, staff, role='admin'):
    person = django_user_model.objects.create_user(
        email=f'{get_random_string(8).lower()}@example.com', password=get_random_string(20),
        role=role, is_staff=staff)
    return person


def _as(person, data):
    return save_record(Actor(user=person, kind='user', source='wcapi'), data, model_key='action')


def test_code_writing_an_unlisted_value_is_refused(action_lists):
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'action': {'en': 'from code'}, 'kanban_column': 'Review'},
                    model_key='action')
    assert refused.value.code == 'value_not_listed' and 'fix the writer' in refused.value.message
    assert 'Review' not in select_lists.lists('action')['kanban_column']
    assert not Action.objects.filter(kanban_column='Review').exists()


def test_code_adds_a_value_on_purpose_and_logs_it(action_lists):
    select_lists.add_value('action', 'kanban_column', 'Review')
    assert 'Review' in select_lists.lists('action')['kanban_column']
    assert Log.objects.filter(purpose='audit', action='list_changed',
                              config__name='action.kanban_column').exists()


def test_a_person_is_asked_first(action_lists, django_user_model):
    staff = _person(django_user_model, staff=True)
    with pytest.raises(Refused) as refused:
        _as(staff, {'action': {'en': 'new column'}, 'kanban_column': 'Review'})
    assert refused.value.code == 'value_not_listed'
    assert refused.value.details['unlisted'] == {'kanban_column': 'Review'}
    assert refused.value.details['may_add'] == {'kanban_column': True}
    assert 'Add it to the list' in refused.value.message
    select_lists.add_value('action', 'kanban_column', 'Review', actor=Actor(user=staff, kind='user'))
    _as(staff, {'action': {'en': 'new column'}, 'kanban_column': 'Review'})


def test_an_ordinary_login_changes_no_list(action_lists, django_user_model):
    clerk = _person(django_user_model, staff=False, role='sales')
    with pytest.raises(Refused) as refused:
        _as(clerk, {'action': {'en': 'x'}, 'kanban_column': 'Review'})
    assert refused.value.details['may_add'] == {'kanban_column': False}
    assert 'ask an admin' in refused.value.message
    with pytest.raises(Refused, match='Only an admin'):
        select_lists.add_value('action', 'kanban_column', 'Review', actor=Actor(user=clerk, kind='user'))


def test_the_list_endpoint_adds_and_replaces(action_lists, django_user_model):
    client = APIClient()
    client.force_authenticate(_person(django_user_model, staff=True))
    r = client.post('/wcapi/_selectlist/', {'model': 'action', 'field': 'kanban_column', 'add': 'Review'},
                    format='json')
    assert r.status_code == 200, r.content
    r = client.post('/wcapi/_selectlist/', {'model': 'action', 'field': 'kanban_column', 'options': [
        {'value': 'Complete', 'label': 'Done'}, {'value': 'Backlog', 'label': 'Backlog'}]}, format='json')
    assert [o['value'] for o in r.json()['data']['options']] == ['Complete', 'Backlog']
    client.force_authenticate(_person(django_user_model, staff=False, role='sales'))
    r = client.post('/wcapi/_selectlist/', {'model': 'action', 'field': 'kanban_column', 'add': 'X'},
                    format='json')
    assert r.status_code == 403


def test_a_stored_value_is_left_alone_and_empty_is_free(action_lists):
    old = Action.objects.create(action={'en': 'older'}, kanban_column='legacy')
    save_record(Actor.system(), {'id': old.pk, 'status': 'open'}, model_key='action')
    assert 'legacy' not in select_lists.lists('action')['kanban_column']
    save_record(Actor.system(), {'action': {'en': 'no purpose'}, 'purpose': ''}, model_key='action')


def test_an_edited_list_keeps_what_else_its_entries_say(action_lists, django_user_model):
    """Renaming one cash category dropped every `expense: false` and `gl_account`: the next refund
    posted as an expense (2026-12-20)."""
    staff = Actor(user=_person(django_user_model, staff=True), kind='user')
    Setting.objects.filter(purpose='wc:model', parent_model='cash').delete()
    make_setting(purpose='wc:model', parent_model='cash', name='cash', config={'selectlists': {'category': [
        {'value': 'standard', 'label': 'Standard', 'expense': False},
        {'value': 'refund', 'label': 'Refund', 'expense': False},
        {'value': 'travel', 'label': 'Travel', 'gl_account': '6100-travel'}, 'plain', {'value': 7, 'label': 'Seven', 'x': 1}]}})
    after = select_lists.replace_list('cash', 'category', [          # what the screen sends: value and label
        {'value': 'travel', 'label': 'Trips'}, {'value': 'refund', 'label': 'Refund'}, {'value': 'plain', 'label': 'Plain'},
        {'value': '7', 'label': 'Seven'}, {'value': 'meals', 'label': 'Meals'}], actor=staff)
    assert after == [{'value': 'travel', 'label': 'Trips', 'gl_account': '6100-travel'},
                     {'value': 'refund', 'label': 'Refund', 'expense': False}, {'value': 'plain', 'label': 'Plain'},
                     {'value': 7, 'label': 'Seven', 'x': 1}, {'value': 'meals', 'label': 'Meals'}]
    stored = Setting.objects.get(purpose='wc:model', parent_model='cash').config['selectlists']['category']
    assert stored == after


REORDERED = {'model': 'action', 'field': 'kanban_column', 'options': [
    {'value': 'Complete', 'label': 'Done'}, {'value': 'Backlog', 'label': 'Backlog'}]}


@pytest.mark.parametrize('role, staff, status', [
    ('admin', False, 200),           # an invited admin holds no is_staff tick: the role is enough (Q731)
    ('sales', False, 403), ('accounting', False, 403), ('agent', False, 403),
    ('sales', True, 403),            # the tick adds a value a save asks about; it does not rewrite a list
])
def test_the_list_editor_is_the_admins(action_lists, django_user_model, role, staff, status):
    client = APIClient()
    client.force_authenticate(_person(django_user_model, staff=staff, role=role))
    r = client.post('/wcapi/_selectlist/', REORDERED, format='json')
    assert r.status_code == status, r.content
    stored = Setting.objects.get(purpose='wc:model', parent_model='action').config['selectlists']['kanban_column']
    assert (stored == REORDERED['options']) is (status == 200)


def test_a_superuser_edits_a_list(action_lists, django_user_model):
    owner = _person(django_user_model, staff=False)
    owner.is_superuser = True
    owner.save(update_fields=['is_superuser'])
    client = APIClient()
    client.force_authenticate(owner)
    assert client.post('/wcapi/_selectlist/', REORDERED, format='json').status_code == 200


def test_a_ticked_login_still_adds_the_value_a_save_asked_about(action_lists, django_user_model):
    clerk = _person(django_user_model, staff=True, role='sales')
    with pytest.raises(Refused) as refused:
        _as(clerk, {'action': {'en': 'x'}, 'kanban_column': 'Review'})
    assert refused.value.details['may_add'] == {'kanban_column': True}
    select_lists.add_value('action', 'kanban_column', 'Review', actor=Actor(user=clerk, kind='user'))
    assert 'Review' in select_lists.lists('action')['kanban_column']
