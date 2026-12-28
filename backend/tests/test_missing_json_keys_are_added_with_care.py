"""ensure_model_defaults adds the JSON keys a record lacks and nothing else (L7b-030): not on a finished
document's lines, not over a value of the wrong type, not on a bare run, and never unseen. (Lines are the
models that declare what their JSON fields hold.)"""
from io import StringIO

import pytest
from django.core.management import call_command

from apps.core.models.log import Log
from apps.transactions.models import Order, OrderLine

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _backup(backup_file, monkeypatch):
    monkeypatch.setitem(globals(), 'BACKUP', backup_file)


def _run(**options):
    out = StringIO()
    if options.get('apply'):
        options['backup'] = BACKUP                 # noqa: F821  _backup sets it
    call_command('ensure_model_defaults', model='orderline', stdout=out, **options)
    return out.getvalue()


def _line(physical, **order):
    """A line whose stored physical is ``physical``, on an order stored with these values."""
    header = Order.objects.create(status='planned')
    line = OrderLine.objects.create(order=header, line_number=1, quantity={'active': 1}, price={'unit': 1.0})
    OrderLine._base_manager.filter(pk=line.pk).update(physical=physical)
    if order:
        Order._base_manager.filter(pk=header.pk).update(**order)
    return line.pk


def _stored(pk):
    return OrderLine._base_manager.filter(pk=pk).values().get()


def test_a_bare_run_writes_nothing_and_apply_adds_only_what_is_missing():
    pk = _line({'weight': 7, 'mine': 1})
    before = _stored(pk)
    assert 'orderline: 1 would be filled' in _run() and _stored(pk) == before
    assert 'orderline: 1 filled' in _run(apply=True)
    after = _stored(pk)
    assert after['physical'].items() > before['physical'].items() and after['version'] == before['version'] + 1
    assert Log.objects.get(action='model_defaults').config['changes']['filled'] == {'orderline': 1}
    _run(apply=True)
    assert _stored(pk) == after and Log.objects.filter(action='model_defaults').count() == 1


@pytest.mark.parametrize('finished', [{'status': 'complete'}, {'metadata': {'health': {'lock': {'by': 1}}}}])
def test_the_lines_of_a_finished_document_stay_as_they_are(finished):
    done, still = _line({'weight': 7}, **finished), _line({'weight': 7})
    before = _stored(done), _stored(still)
    out = _run(apply=True)
    assert 'orderline: 1 left as they are' in out and 'orderline: 1 filled' in out
    assert _stored(done) == before[0] and _stored(still) != before[1]


def test_a_value_of_the_wrong_type_is_reported_and_kept():
    pk = _line('seven')
    assert 'orderline.physical: wrong type on 1 record(s)' in _run(apply=True)
    assert _stored(pk)['physical'] == 'seven'


def test_the_nightly_task_applies():
    from apps.support.scheduler.tasks import task_ensure_model_defaults
    pk = _line({'weight': 7})
    assert task_ensure_model_defaults.apply(kwargs={'model': 'orderline'}).get()['success'] is True
    assert len(_stored(pk)['physical']) > 1
