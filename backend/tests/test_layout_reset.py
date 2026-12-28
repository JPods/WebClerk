"""Reset one part of a model's layout to the code default (Bill, 2026-10-29; Q801): an admin or a superuser, the
other parts and the rest of the definition untouched, the old part kept in the Log."""
import pytest
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

from apps.core.models import Setting
from apps.core.models.log import Log
from apps.core import layouts
from apps.core.services import access, select_lists
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from tests.conftest import make_setting

pytestmark = pytest.mark.django_db

BROKEN = {'default': {'columns': ['no_such_field']}}
MINE = {'default': {'sections': ['mine']}}


@pytest.fixture
def action_def():
    Setting.objects.filter(purpose='wc:model', parent_model='action').delete()
    d = make_setting(purpose='wc:model', parent_model='action', name='action', config={
        'access': access.default_access('action'),
        'selectlists': {'purpose': [{'value': 'alice', 'label': 'Alice'}]},
        'layout': {'list': BROKEN, 'form': MINE}})
    access.clear_cache()
    return d


def _reset(user, setting, part):
    client = APIClient()
    client.force_authenticate(user)
    return client.post(f'/wcapi/setting/{setting.pk}/layout_reset/', {'part': part}, format='json')


def _person(django_user_model, **is_a):
    return django_user_model.objects.create_user(
        email=f'{get_random_string(8).lower()}@example.fake', password=get_random_string(20), **{'role': 'admin', **is_a})


@pytest.fixture
def owner(django_user_model):
    return _person(django_user_model, is_staff=True, is_superuser=True)


def test_a_superuser_resets_one_part(action_def, owner):
    r = _reset(owner, action_def, 'list')
    assert r.status_code == 200, r.content
    config = Setting.objects.get(pk=action_def.pk).config
    assert config['layout']['list'] != BROKEN and config['layout']['list'] == layouts.build('action')['list']
    assert config['layout']['form'] == MINE
    assert config['selectlists']['purpose'][0]['value'] == 'alice'
    entry = Log.objects.filter(purpose='audit', action='layout_reset').latest('id')
    assert entry.config['changes']['list']['old'] == BROKEN and entry.user_id == owner.pk


def test_a_reset_is_a_new_version_so_a_form_opened_before_it_is_refused(action_def, owner):
    """L8b-001, L8b-003: the write went beside Setting.save, so a stale form saved the old layout back."""
    opened = Setting.objects.get(pk=action_def.pk)
    assert _reset(owner, action_def, 'list').status_code == 200
    now = Setting.objects.get(pk=action_def.pk)
    assert now.version > opened.version and now.dt_modified >= opened.dt_modified
    with pytest.raises(Refused) as refused:
        save_record(Actor(user=owner, kind='user'), {'id': opened.pk, 'config': opened.config},
                    model_key='setting', expected_version=opened.version)
    assert refused.value.status == 412


@pytest.mark.parametrize('staff', [True, False])
def test_an_admin_resets_too(action_def, django_user_model, staff):
    """Q801: "admin. If we make it superuser, users may assign superuser to everyone"."""
    admin = _person(django_user_model, is_staff=staff)
    r = _reset(admin, action_def, 'list')
    assert r.status_code == 200, r.content
    assert Setting.objects.get(pk=action_def.pk).config['layout']['list'] == layouts.build('action')['list']
    assert Log.objects.filter(purpose='audit', action='layout_reset').latest('id').user_id == admin.pk


@pytest.mark.parametrize('role', ['sales', 'accounting', 'rep'])
def test_no_other_role_resets(action_def, django_user_model, role):
    r = _reset(_person(django_user_model, is_staff=True, role=role), action_def, 'list')
    assert r.status_code == 403, r.content
    assert Setting.objects.get(pk=action_def.pk).config['layout']['list'] == BROKEN


def test_unknown_part_is_refused(action_def, owner):
    r = _reset(owner, action_def, 'menus')
    assert r.status_code == 400 and r.json()['error']['code'] == 'layout_part_unknown'


def test_a_definition_with_a_fault_is_not_saved_and_the_fault_is_named(action_def):
    """The services write a definition through Setting.save, whose checks a queryset update skipped."""
    config = {**action_def.config, 'defaults': {'fields': {'no_such_field': 1}}}
    Setting.objects.filter(pk=action_def.pk).update(config=config)
    with pytest.raises(Refused) as refused:
        select_lists.add_value('action', 'purpose', 'new one')
    assert refused.value.code == 'definition_invalid' and 'no_such_field' in refused.value.message


def test_a_list_change_and_a_parade_s_feedback_are_new_versions_too(action_def, owner):
    before = action_def.version
    select_lists.add_value('action', 'purpose', 'new one')
    listed = Setting.objects.get(pk=action_def.pk).version
    assert listed > before
    client = APIClient()
    client.force_authenticate(owner)
    r = client.post(f'/wcapi/setting/{action_def.pk}/parade_feedback/',
                    {'parade': 'list', 'decision': 'keep', 'notes': 'good'}, format='json')
    assert r.status_code == 200, r.content
    now = Setting.objects.get(pk=action_def.pk)
    assert now.version > listed and now.prefs['parades']['list']['decision'] == 'keep'
