"""A log entry is deleted by no one until it is 3 years old, then by an admin or a superuser (Bill, 2026-12-26,
Q726: "yes, unless 3 years old, then admin can delete"). One rule for every way a row is removed."""
from datetime import datetime, timedelta, timezone

import pytest
from django.core.management import call_command
from django.db import transaction
from rest_framework.test import APIClient

from apps.core.models import Contact, Log, Setting
from apps.core.services import access
from apps.core.services.delete import delete_record
from apps.core.services.door import _ACTING, Actor, Refused

pytestmark = pytest.mark.django_db

ALLOWED = ['superuser', 'admin']
REFUSED = ['accounting', 'sales', 'rep', 'agent', 'customer', 'vendor']


@pytest.fixture(autouse=True)
def _every_role_has_the_delete_flag():
    """The rule must hold whatever an installation grants, so here every role may delete log rows."""
    call_command('seed_model_definitions', model='log', verbosity=0)
    definition = Setting.objects.get(purpose='wc:model', parent_model='log')
    config = dict(definition.config)
    full = {'view': ['@all'], 'edit': ['@all'], 'scope': {}, 'create': True, 'delete': True}
    config['access'] = {**config['access'], 'roles': {**config['access'].get('roles', {}),
                                                      **{r: dict(full) for r in ALLOWED + REFUSED}}}
    Setting.objects.filter(pk=definition.pk).update(config=config)
    access.clear_cache()
    yield
    access.clear_cache()


def _login(role):
    return Contact.objects.create(email=f'{role}@example.com', role='admin' if role == 'superuser' else role,
                                  is_superuser=role == 'superuser', is_staff=role in ALLOWED)


def _entry(days, purpose='audit', action='updated'):
    log = Log.write(purpose, action, model_name='order', record_id=7)
    made = datetime.now(timezone.utc) - timedelta(days=days)
    Log.objects.filter(pk=log.pk).update(dt_created=int(made.timestamp() * 1000))
    log.refresh_from_db()
    return log


YOUNG, OLD = 1094, 1097            # three years are 1095 or 1096 days


@pytest.mark.parametrize('role', ALLOWED + REFUSED)
def test_no_role_deletes_an_entry_under_three_years_old(role):
    log = _entry(YOUNG)
    with pytest.raises(Refused) as refused:
        delete_record(Actor(user=_login(role)), 'log', log.pk, visible_only=False)
    assert refused.value.code == 'log_kept' and refused.value.status == 409
    when = datetime.fromtimestamp(refused.value.details['deletable_from'] / 1000, tz=timezone.utc)
    assert f'{when:%Y-%m-%d}' in refused.value.message and 'who did what' in refused.value.message
    assert when.year == datetime.fromtimestamp(log.dt_created / 1000, tz=timezone.utc).year + 3
    assert Log.objects.filter(pk=log.pk).exists()


@pytest.mark.parametrize('role', ALLOWED)
def test_an_admin_or_a_superuser_deletes_one_over_three_years_old(role):
    log = _entry(OLD, action='unlocked')
    assert delete_record(Actor(user=_login(role)), 'log', log.pk).deleted
    assert not Log.objects.filter(pk=log.pk).exists()


@pytest.mark.parametrize('role', REFUSED)
def test_no_other_role_deletes_one_over_three_years_old(role):
    log = _entry(OLD)
    with pytest.raises(Refused) as refused:
        delete_record(Actor(user=_login(role)), 'log', log.pk, visible_only=False)
    assert refused.value.code == 'log_delete_is_admins'
    assert Log.objects.filter(pk=log.pk).exists()


@pytest.mark.parametrize('role, days, status', [
    ('superuser', YOUNG, 409), ('admin', YOUNG, 409), ('superuser', OLD, 200), ('admin', OLD, 200)])
def test_over_the_web(role, days, status):
    log = _entry(days)
    client = APIClient()
    client.force_authenticate(_login(role))
    # A date in the request is not the entry's: the stored one decides.
    response = client.delete(f'/wcapi/log/{log.pk}/', {'dt_created': 1}, format='json')
    assert response.status_code == status, response.content
    assert Log.objects.filter(pk=log.pk).exists() == (status != 200)


def test_an_act_as_and_a_connection_are_not_an_admin():
    from types import SimpleNamespace
    log = _entry(OLD)
    connection = SimpleNamespace(pk=1, is_active=True, status='active', role='admin')
    for actor in (Actor(user=_login('agent'), acting_as='admin'), Actor.for_connection(connection)):
        token = _ACTING.set(actor)
        try:
            with pytest.raises(Refused), transaction.atomic():
                Log.objects.filter(pk=log.pk).delete()
        finally:
            _ACTING.reset(token)
    assert Log.objects.filter(pk=log.pk).exists()


@pytest.mark.parametrize('role', ALLOWED + REFUSED)
def test_a_bulk_delete_with_one_young_entry_deletes_none(role):
    rows = [_entry(OLD), _entry(YOUNG), _entry(OLD)]
    token = _ACTING.set(Actor(user=_login(role)))
    try:
        with pytest.raises(Refused), transaction.atomic():
            Log.objects.filter(pk__in=[r.pk for r in rows]).delete()
        assert Log.objects.filter(pk__in=[r.pk for r in rows]).count() == 3
        old = Log.objects.filter(pk__in=[rows[0].pk, rows[2].pk])
        if role in ALLOWED:
            assert old.delete()[0] == 2
        else:
            with pytest.raises(Refused), transaction.atomic():
                old.delete()
            assert old.count() == 2
    finally:
        _ACTING.reset(token)


def test_django_admins_bulk_action_meets_the_rule():
    from types import SimpleNamespace
    from django.contrib import admin
    from django.core.exceptions import ValidationError
    from apps.core.admin_door import WcAdminMixin
    screen = type('LogAdmin', (WcAdminMixin, admin.ModelAdmin), {})(Log, admin.site)
    request = SimpleNamespace(user=_login('superuser'))
    young, old = _entry(YOUNG), _entry(OLD)
    with pytest.raises(ValidationError):
        screen.delete_queryset(request, Log.objects.filter(pk=young.pk))
    screen.delete_queryset(request, Log.objects.filter(pk=old.pk))
    assert list(Log.objects.filter(pk__in=[young.pk, old.pk]).values_list('pk', flat=True)) == [young.pk]


def test_a_manage_merge_deletes_no_young_entry():
    winner, loser = _entry(OLD), _entry(YOUNG)
    client = APIClient()
    client.force_authenticate(_login('admin'))
    response = client.post('/wcapi/_manage/', {'action': 'merge_records', 'params': {
        'model': 'log', 'winner_id': winner.pk, 'loser_ids': [loser.pk]}}, format='json')
    assert response.status_code == 409 and response.json()['error']['code'] == 'kind_not_merged', response.content
    assert Log.objects.filter(pk=loser.pk).exists()


@pytest.mark.parametrize('actor', [None, Actor.system()])
def test_with_no_login_nothing_is_deleted_whatever_its_age(actor):
    young, old = _entry(YOUNG), _entry(OLD)
    token = _ACTING.set(actor)
    try:
        for log, code in ((young, 'log_kept'), (old, 'log_delete_is_admins')):
            with pytest.raises(Refused) as refused, transaction.atomic():
                Log.objects.filter(pk=log.pk).delete()
            assert refused.value.code == code
    finally:
        _ACTING.reset(token)
    assert Log.objects.filter(pk__in=[young.pk, old.pk]).count() == 2


def test_a_shell_command_deletes_old_entries_only_for_a_named_admin(tmp_path, monkeypatch):
    from django.core.management import CommandError
    from apps.core.services import data_set
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'demo')      # a table is dropped on demo data only
    empty = tmp_path / 'none.json'
    empty.write_text('[]')
    Log.objects.all().update(dt_created=1)          # what this database was made with
    old = _entry(OLD)
    _login('sales')
    for by in ('', 'nobody@example.com', 'sales@example.com'):
        with pytest.raises(CommandError, match='needs --by'):
            call_command('data_load_json', 'core.Log', str(empty), drop=True, by=by)
        assert Log.objects.filter(pk=old.pk).exists()
    admin = _login('admin')
    young = _entry(YOUNG)
    with pytest.raises(Refused), transaction.atomic():
        call_command('data_load_json', 'core.Log', str(empty), drop=True, by=admin.email)
    assert Log.objects.filter(pk__in=[old.pk, young.pk]).count() == 2
    Log.objects.filter(dt_created__gt=old.dt_created).update(dt_created=old.dt_created)
    call_command('data_load_json', 'core.Log', str(empty), drop=True, by=admin.email.upper())
    assert not Log.objects.filter(pk__in=[old.pk, young.pk]).exists()


def test_deleting_the_record_or_the_person_an_entry_names_leaves_it():
    from apps.core.models import Action
    person, action = _login('sales'), Action.objects.create(status='open', security_level=1)
    log = Log.write('audit', 'updated', user=person, model_name='action', record_id=action.pk)
    action.delete()
    person.delete()
    assert Log.objects.filter(pk=log.pk).exists()


def test_an_entry_with_no_date_is_kept():
    log = _entry(OLD)
    Log.objects.filter(pk=log.pk).update(dt_created=0)
    with pytest.raises(Refused) as refused:
        delete_record(Actor(user=_login('superuser')), 'log', log.pk)
    assert refused.value.code == 'log_kept' and 'no date' in refused.value.message


def test_no_caller_dates_an_entry():
    """An entry is dated by the server when it is written, so none is born old, and none is redated."""
    from apps.core.services.save import save_record
    from apps.core.services.verbs import run
    boss = Actor(user=_login('superuser'))
    try:
        run(boss, 'new', 'log', {'purpose': 'audit', 'dt_created': 1})
    except Refused:
        pass
    assert not Log.objects.filter(dt_created__lt=1_600_000_000_000).exists()
    log = _entry(YOUNG)
    with pytest.raises(Refused):
        save_record(boss, {'model_name': 'log', 'id': log.pk, 'dt_created': 1, '_unlock': ['dt_created']})
    was = log.dt_created
    log.refresh_from_db()
    assert log.dt_created == was


@pytest.mark.parametrize('made, until', [
    ((2023, 12, 26, 10, 0), (2026, 12, 26, 10, 0)), ((2024, 2, 29, 5, 30), (2027, 3, 1, 5, 30))])
def test_three_years_are_counted_on_the_calendar(made, until):
    from apps.core.models.log import deletable_from
    ms = int(datetime(*made, tzinfo=timezone.utc).timestamp() * 1000)
    assert deletable_from(ms) == datetime(*until, tzinfo=timezone.utc)


def test_the_commands_that_empty_a_database_leave_the_log():
    import inspect
    from io import StringIO
    from apps.core.management.commands import populate_dummy_data, reset_database
    assert "'core.Log'" in inspect.getsource(reset_database)
    out = StringIO()
    call_command(populate_dummy_data.Command(), dry_run=True, stdout=out)
    assert 'core.Contact' in out.getvalue() and 'core.Log' not in out.getvalue()


def test_no_admin_function_loads_a_fixture_file():
    """It wrote rows past the save door and the log's own rule."""
    from apps.core.admin_functions import list_functions
    assert not [f for f in list_functions() if 'import_records' in str(f)]
