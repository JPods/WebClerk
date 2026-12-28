"""The parade doors the w1 review left open (critic/fix-w1-diff.md, check 6): a customer could
write on a Report and read every report, model and layout gap; two feedback routes answered 500
to everyone (``user.username`` does not exist) and were open to any login."""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Report, Setting
from tests.command_roles import shipped_access  # noqa: F401  the fixture

pytestmark = pytest.mark.django_db

OUTSIDE = ['customer', 'buyer', 'vendor', 'manufacturer', 'assignee', 'user', None]


def _client(role):
    client = APIClient()
    if role:
        client.force_authenticate(user=Contact.objects.create(email=f'{role}-parade@example.com', role=role))
    return client


@pytest.fixture
def report(db):
    return Report.objects.create(name='zz Parade Gate', target_model='order', is_active=True, security_level=1,
                                 config={'sample_data': {'ida': 'ZZ-1'}})


@pytest.fixture
def setting(db):
    made, _ = Setting.authorized_update_or_create(
        ida='zz-parade-gate', defaults={'name': 'zz Parade Gate', 'purpose': 'zz:test', 'is_active': True,
                                        'security_level': 1, 'config': {}})
    return made


@pytest.mark.parametrize('role', OUTSIDE)
def test_the_report_parade_and_the_layout_audit_are_for_staff(role, report):
    client = _client(role)
    for path in ('/wcapi/_parade_manifest/', f'/wcapi/_parade_preview/?report_id={report.pk}', '/wcapi/_layout_parade/'):
        answer = client.get(path)
        assert answer.status_code in (401, 403), path
        assert 'zz Parade Gate' not in answer.content.decode()


@pytest.mark.parametrize('role', OUTSIDE)
def test_someone_outside_the_company_writes_no_feedback(role, report, setting, settings):
    settings.DEBUG = True
    client = _client(role)
    posts = ((f'/wcapi/report/{report.pk}/parade_feedback/', {'decision': 'Keep', 'notes': 'n'}),
             ('/wcapi/_setting_parade_feedback/', {'setting_id': setting.pk, 'feedback': 'understood'}),
             ('/wcapi/_test_parade_feedback/', {'test_id': 'zz::gate', 'feedback': 'understood'}))
    for path, body in posts:
        assert client.post(path, body, format='json').status_code in (401, 403), path
    report.refresh_from_db()
    setting.refresh_from_db()
    assert 'parade_feedback' not in report.config and 'parade_feedback' not in (setting.prefs or {})
    assert not Setting.objects.filter(ida='test-parade-feedback').exists()


def test_staff_walk_the_report_parade_and_leave_feedback(report, shipped_access):  # noqa: F811
    client = _client('sales')
    assert client.get('/wcapi/_parade_manifest/').status_code == 200
    assert client.get('/wcapi/_parade_preview/', {'report_id': report.pk}).status_code == 200
    assert client.get('/wcapi/_layout_parade/').status_code == 200
    was = report.version
    path = f'/wcapi/report/{report.pk}/parade_feedback/'
    answer = client.post(path, {'decision': 'Keep', 'notes': 'n'}, format='json')
    assert answer.status_code == 200, answer.content
    report.refresh_from_db()
    kept = report.config['parade_feedback']
    assert (kept['decision'], kept['notes']) == ('Keep', 'n') and kept['user_id'] and kept['dt_feedback'].endswith('Z')
    assert report.config['sample_data'] == {'ida': 'ZZ-1'} and report.version > was
    assert client.post(path, {'decision': 'maybe'}, format='json').status_code == 400


def test_a_report_the_parade_does_not_show_them_takes_no_feedback(report):
    Report.objects.filter(pk=report.pk).update(security_level=0)          # unpublished: an admin's, not sales'
    answer = _client('sales').post(f'/wcapi/report/{report.pk}/parade_feedback/', {'decision': 'Keep'}, format='json')
    assert answer.status_code == 404
    report.refresh_from_db()
    assert 'parade_feedback' not in report.config


def test_setting_feedback_is_saved_with_who_reviewed(setting):
    client = _client('sales')
    answer = client.post('/wcapi/_setting_parade_feedback/', {'setting_id': setting.pk, 'feedback': 'understood', 'notes': 'n'},
                         format='json')
    assert answer.status_code == 200, answer.content           # it answered 500 to everyone
    setting.refresh_from_db()
    assert setting.prefs['parade_feedback']['reviewed_by'] == 'sales-parade@example.com'
    assert setting.prefs['parade_feedback']['choice'] == 'understood'


def test_setting_feedback_is_only_on_a_setting_the_parade_shows_them(setting):
    Setting.objects.filter(pk=setting.pk).update(security_level=0)       # unpublished: an admin's, not sales'
    client = _client('sales')
    answer = client.post('/wcapi/_setting_parade_feedback/', {'setting_id': setting.pk, 'feedback': 'understood'}, format='json')
    assert answer.status_code == 404
    setting.refresh_from_db()
    assert 'parade_feedback' not in (setting.prefs or {})


def test_test_feedback_is_an_admins_on_a_developers_server(settings):
    body = {'test_id': 'zz::gate', 'feedback': 'understood', 'notes': 'n'}
    settings.DEBUG = True
    assert _client('sales').post('/wcapi/_test_parade_feedback/', body, format='json').status_code == 403
    admin = _client('admin')
    answer = admin.post('/wcapi/_test_parade_feedback/', body, format='json')
    assert answer.status_code == 200, answer.content           # it answered 500 to everyone
    first = Setting.objects.get(ida='test-parade-feedback')
    again = admin.post('/wcapi/_test_parade_feedback/', {**body, 'test_id': 'tests/test_zz.py::second'}, format='json')
    assert again.status_code == 200, again.content
    stored = Setting.objects.get(ida='test-parade-feedback')
    assert set(stored.config) >= {'zz::gate', 'tests/test_zz.py::second'} and stored.version > first.version
    kept = stored.config['zz::gate']
    assert kept['reviewed_by'] == 'admin-parade@example.com'
    settings.DEBUG = False
    assert admin.post('/wcapi/_test_parade_feedback/', {**body, 'test_id': 'zz::other'}, format='json').status_code == 404
    assert 'zz::other' not in Setting.objects.get(ida='test-parade-feedback').config


def test_the_model_list_names_only_what_the_role_may_view():
    from apps.core.services.door import Actor
    from apps.core.services.role_filter import get_allowed_fields

    def names(role):
        user = Contact.objects.create(email=f'{role}-models@example.com', role=role)
        client = APIClient()
        client.force_authenticate(user=user)
        data = client.get('/wcapi/_model_list/').json()['data']
        assert data['model_names'] == [m['name'] for m in data['models']] and data['count'] == len(data['models'])
        assert all(get_allowed_fields(Actor(user=user), name, mode='view') for name in data['model_names'])
        return set(data['model_names'])

    admin, customer, nobody = names('admin'), names('customer'), names('user')
    assert 'order' in admin and 'gl_journal' in admin
    assert customer < admin and 'gl_journal' not in customer and 'journal_batch' not in customer
    assert not (nobody - {'setting'}) and 'order' not in nobody       # a login with no role


def test_the_model_list_offers_only_what_opens_as_a_list():
    """wc, gantt and databrowser are sections of the Setting model, with no records of their own; a
    registered database view is offered where the database has it, to those who may query views."""
    from django.db import connection
    from apps.core.models import Setting
    from tests.conftest import make_setting
    Setting.objects.filter(ida='wc-views').delete()
    config = {'views': {'made_view': {'label': 'Made'}, 'never_made': {'label': 'Never'}}}
    make_setting(ida='wc-views', name='views', purpose='wc:system', config=config)
    with connection.cursor() as cursor:
        cursor.execute('CREATE VIEW made_view AS SELECT 1 AS id')

    def answered(role):
        client = APIClient()
        client.force_authenticate(user=Contact.objects.create(email=f'{role}-views@example.com', role=role))
        return client.get('/wcapi/_model_list/').json()['data']

    staff = answered('sales')
    assert staff['views'] == {'made_view': {'label': 'Made'}}
    assert 'setting' in staff['model_names'] and not {'wc', 'gantt', 'databrowser'} & set(staff['model_names'])
    assert answered('customer')['views'] == {}
