"""Every report run for a person leaves a record (Bill, 2026-11-29).

"I think we should log every report printed, when, by who... add a stack for 20 or so uses with
.metadata.used[{id, ida, who, when, how many records,...}] Perhaps we allow the users to set a
report.config.log.count".
"""
import threading
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


def _client(role='admin', **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role,
                                  name_first='Pat', name_last='Printer', **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


def _report(**config):
    from apps.core.models import Report
    return Report.objects.create(name='Invoice print', target_model='invoice', is_active=True,
                                 config=config or {})


def _invoice():
    from apps.transactions.models import Invoice
    return Invoice.objects.create(security_level=1)


def _run(client, report, record_id, **extra):
    """GET /wcapi/report/run/ (PDF). Not ?format=: DRF reads it as a renderer and answers 404."""
    params = {'report': report.name, 'model': 'invoice', **({'id': record_id} if record_id else {}), **extra}
    return client.get('/wcapi/report/run/', params)


def _logs():
    return list(Log.objects.filter(purpose='report-use').order_by('pk'))


def test_a_run_leaves_one_log_entry_with_who_when_and_what():
    client, user = _client()
    report, inv = _report(), _invoice()
    response = _run(client, report, inv.pk, who='Someone Else', name='Someone Else')
    assert response.status_code == 200, response.content
    [entry] = _logs()
    d = entry.config['details']
    assert entry.action == 'printed' and entry.user_id == user.pk and entry.record_id == report.pk
    assert d['who'] == {'id': user.pk, 'name': 'Pat Printer'}
    assert (d['report_id'], d['model'], d['count'], d['output'], d['ids']) == (report.pk, 'invoice', 1, 'pdf', [inv.pk])
    assert d['when'] > 0 and 'Someone Else' not in str(entry.config)


def test_the_report_keeps_the_use_newest_first_with_the_record_it_printed():
    client, user = _client()
    report, first, second = _report(), _invoice(), _invoice()
    _run(client, report, first.pk)
    _run(client, report, second.pk)
    report.refresh_from_db()
    used = report.metadata['used']
    assert [u['id'] for u in used] == [second.pk, first.pk]
    assert used[0]['ida'] == second.ida and used[0]['who']['id'] == user.pk
    assert used[0]['count'] == 1 and used[0]['model'] == 'invoice' and used[0]['output'] == 'pdf'
    assert report.metadata['flow']['use_count'] == 2


def test_the_stack_trims_to_the_configured_count():
    client, _ = _client()
    report, inv = _report(log={'count': 3}), _invoice()
    for _ in range(5):
        _run(client, report, inv.pk)
    report.refresh_from_db()
    assert len(report.metadata['used']) == 3 and len(_logs()) == 5


def test_count_zero_keeps_no_stack_but_still_logs():
    client, _ = _client()
    report, inv = _report(log={'count': 0}), _invoice()
    _run(client, report, inv.pk)
    report.refresh_from_db()
    assert report.metadata.get('used') == [] and len(_logs()) == 1


def test_the_default_is_twenty():
    from apps.core.services import report_use
    report = _report()
    assert report_use.kept(report) == 20


@pytest.mark.parametrize('value', [201, -1, 'many', 2.5])
def test_a_count_outside_0_to_200_is_refused_with_coaching(value):
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    client, user = _client()
    report = _report()
    with pytest.raises(Refused) as caught:
        save_record(Actor(user=user, kind='user'), {'config': {'log': {'count': value}}},
                    model_key='report', record_id=report.pk, expected_version=report.version)
    assert caught.value.code == 'log_count' and '200' in caught.value.message


def test_no_save_changes_the_stack_and_says_so():
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    client, user = _client()
    report, inv = _report(), _invoice()
    _run(client, report, inv.pk)
    report.refresh_from_db()
    stored = report.metadata['used']
    out = save_record(Actor(user=user, kind='user'),
                      {'description': 'edited', 'metadata': {'used': []}},
                      model_key='report', record_id=report.pk, expected_version=report.version)
    report.refresh_from_db()
    assert report.metadata['used'] == stored and report.description == 'edited'
    assert 'metadata.used' in str(out)


def test_writing_the_stack_does_not_move_the_version():
    client, _ = _client()
    report, inv = _report(), _invoice()
    before = report.version
    _run(client, report, inv.pk)
    report.refresh_from_db()
    assert report.version == before


@pytest.mark.django_db(transaction=True)
def test_two_runs_at_once_both_land():
    from django.db import connection
    from apps.core.services import report_use
    _client()
    report = _report()
    user = Contact.objects.first()
    barrier = threading.Barrier(2)

    def one():
        try:
            barrier.wait()
            report_use.record(report, user, output='html', model='invoice', count=3, ids=[1, 2, 3])
        finally:
            connection.close()

    threads = [threading.Thread(target=one) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    report.refresh_from_db()
    assert len(report.metadata['used']) == 2 and report.metadata['flow']['use_count'] == 2


def test_a_failed_run_is_logged_with_why_and_not_stacked():
    client, user = _client()
    report, inv = _report(), _invoice()
    with mock.patch('apps.core.services.render_report._load_single_record', side_effect=RuntimeError('boom')):
        response = _run(client, report, inv.pk)
    assert response.status_code == 500
    [entry] = _logs()
    assert entry.action == 'failed' and 'RuntimeError' in entry.config['details']['reason']
    report.refresh_from_db()
    assert not (report.metadata or {}).get('used')


def test_there_is_no_sample_mode_and_no_file_is_read():
    """D2-09: ?sample=true joined the caller's `model` into a file path and served the file through
    the report. The parameter is gone: the run is an ordinary one, on records, and is counted."""
    from pathlib import Path
    from unittest import mock
    client, _ = _client()
    report, inv = _report(sample_data={'ida': 'S-SAMPLE-1', 'lines': []}), _invoice()
    with mock.patch.object(Path, 'read_text', side_effect=AssertionError('a file was read')):
        response = client.get('/wcapi/report/run/', {'report': report.name, 'model': 'invoice', 'id': inv.pk,
                                                     'sample': 'true'})
    assert response.status_code == 200, response.content
    assert b'S-SAMPLE-1' not in response.content
    assert len(_logs()) == 1
    import apps.core.views.report_view as view
    assert not hasattr(view, 'SAMPLE_DATA_DIR')


def test_a_list_report_caps_its_ids_and_carries_no_record():
    from apps.core.services import report_use
    _client()
    report = _report()
    user = Contact.objects.first()
    report_use.record(report, user, output='pdf', model='invoice', count=5000, ids=list(range(1, 5001)))
    [entry] = _logs()
    d = entry.config['details']
    assert len(d['ids']) == report_use.IDS_KEPT and d['ids_total'] == 5000
    report.refresh_from_db()
    assert 'id' not in report.metadata['used'][0] and report.metadata['used'][0]['count'] == 5000


def test_a_browser_print_is_logged_as_the_login():
    client, user = _client('sales')
    report, inv = _report(), _invoice()
    response = client.post('/wcapi/_manage/', {'action': 'log_report_print', 'params': {
        'report_id': report.pk, 'model': 'invoice', 'record_id': inv.pk, 'who': 'Not Me'}}, format='json')
    assert response.status_code == 200, response.content
    [entry] = _logs()
    assert entry.user_id == user.pk and entry.config['details']['output'] == 'print'
    report.refresh_from_db()
    assert report.metadata['used'][0]['id'] == inv.pk


def test_a_registry_export_is_logged():
    client, user = _client()
    with mock.patch('apps.core.services.report_registry._get_executor',
                    return_value=lambda p, actor: {'rows': [{'a': 1}, {'a': 2}]}):
        response = client.post('/wcapi/_manage/', {'action': 'export_report', 'params': {'report_key': 'k1'}},
                               format='json')
    assert response.status_code == 200, response.content
    [entry] = _logs()
    assert entry.config['details']['count'] == 2 and entry.config['details']['output'] == 'export'
