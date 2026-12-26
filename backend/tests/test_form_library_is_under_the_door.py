"""Form library checkout and submit are under the door's authority (bundle door review B4; L7c-003,
L7c-004; Q572: the role decides, not the tick-box).

Checkout writes its Report through the save door as the person asking. Submit is for a person
whose role may change that Report and may create a Bundle.
"""
import uuid

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Report
from apps.sync.models import Bundle, Connection

pytestmark = pytest.mark.django_db


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _form(**kw):
    return {'uuid': str(uuid.uuid4()),
            'form_data': {'ida': 'zz-form', 'name': 'zz Library form', 'target_model': 'invoice',
                          'category': 'form', 'config': {'form': {'rows': [1]}}, **kw}}


@pytest.fixture
def library():
    return Connection.objects.create(name='Mac-Andi', type='api', status='active')


@pytest.mark.parametrize('role', ['warehouse', 'sales', 'support', 'customer'])
def test_the_staff_tick_box_does_not_check_out_a_form(role, library):
    body = _form()
    response = _client(role, is_staff=True).post('/wcapi/sync/form-library/checkout/', body, format='json')
    assert response.status_code == 403, response.content
    assert not Report.objects.filter(uuid=body['uuid']).exists()
    assert not Bundle.objects.exists()


def test_an_admin_checks_out_a_form_and_the_report_is_the_doors(library):
    body = _form()
    response = _client('admin').post('/wcapi/sync/form-library/checkout/', body, format='json')
    assert response.status_code == 200, response.content
    report = Report.objects.get(uuid=body['uuid'])
    assert report.name == 'zz Library form' and report.config['form'] == {'rows': [1]}
    assert report.config['library_original']['form'] == {'rows': [1]}
    assert report.ida, 'the door numbers it'
    assert Bundle.objects.filter(config__action='form_checkout', config__form_uuid=body['uuid']).count() == 1


def test_checking_out_again_keeps_local_edits(library):
    body = _form()
    admin = _client('admin')
    admin.post('/wcapi/sync/form-library/checkout/', body, format='json')
    report = Report.objects.get(uuid=body['uuid'])
    report.config = {**report.config, 'form': {'rows': [1, 2]}}
    report.save()
    body['form_data']['config'] = {'form': {'rows': [9]}}
    response = admin.post('/wcapi/sync/form-library/checkout/', body, format='json')
    assert response.status_code == 200, response.content
    report.refresh_from_db()
    assert report.config['form'] == {'rows': [1, 2]} and report.config['library_original']['form'] == {'rows': [9]}


def test_a_checked_out_form_brings_no_hook(library):
    body = _form(config={'form': {'rows': [1]}, 'hooks': {'points': {'zz': []}}})
    response = _client('admin').post('/wcapi/sync/form-library/checkout/', body, format='json')
    assert response.status_code != 200
    assert not Report.objects.filter(uuid=body['uuid']).exists() and not Bundle.objects.exists()


@pytest.mark.parametrize('role', ['customer', 'warehouse', 'sales', 'rep'])
def test_a_login_that_may_not_change_the_report_does_not_submit_it(role, library):
    report = Report.objects.create(name='zz Invoice form', category='form', config={'form': {'rows': [1]}})
    response = _client(role).post('/wcapi/sync/form-library/submit/', {'report_id': report.pk}, format='json')
    assert response.status_code in (403, 404), response.content
    assert not Bundle.objects.exists()


def test_an_admin_submits_a_form(library):
    report = Report.objects.create(name='zz Invoice form', category='form', config={'form': {'rows': [1]}})
    response = _client('admin').post('/wcapi/sync/form-library/submit/', {'report_id': report.pk}, format='json')
    assert response.status_code == 200, response.content
    bundle = Bundle.objects.get(config__action='form_submission')
    assert bundle.get_payload()['uuid'] == str(report.uuid)
