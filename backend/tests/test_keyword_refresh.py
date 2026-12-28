"""The keyword refresh reaches every model (Q434 follow-up, 2026-12-20).

It failed on almost every run from at least 2026-08-30: running the task loaded three scheduler
models that never had tables, and the refresh stopped at the first of them. Every model after them
(connections, quotes, orders, invoices, purchases, receipts, cash, projects) was never refreshed.
"""
import importlib

import pytest
from django.apps import apps
from django.conf import settings
from django.db import connection

from apps.core.models import Action, Contact
from apps.support.scheduler.tasks import task_refresh_keywords
from apps.transactions.models import Cash, Project
from common import tasks
from common.models import BaseModel

pytestmark = pytest.mark.django_db


def _shipped_models():
    """The app's own models: other test files define some without tables in the same process."""
    return [m for m in apps.get_models() if m.__module__.startswith(('apps.', 'common.'))]


@pytest.fixture(autouse=True)
def only_shipped_models(monkeypatch):
    class Registry:
        get_models = staticmethod(_shipped_models)
    monkeypatch.setattr(tasks, 'apps', Registry)


def _pending(record, refs=None):
    """The record as a save outside the door leaves it: marked pending, its words out of date."""
    model = type(record)
    row = model._default_manager.filter(pk=record.pk).values('refs', 'metadata').get()
    row['metadata'].setdefault('flags', {})['keywords_pending'] = True
    model._default_manager.filter(pk=record.pk).update(
        refs={**(row['refs'] or {}), 'keywords': [], **(refs or {})}, metadata=row['metadata'])
    return record


def _state(record):
    row = type(record)._default_manager.filter(pk=record.pk).values('refs', 'metadata').get()
    return row['refs'], row['metadata']['flags']['keywords_pending']


def _drain():
    while task_refresh_keywords.run()['processed']:
        pass


def test_every_model_a_scheduled_task_loads_has_a_table():
    for entry in settings.CELERY_BEAT_SCHEDULE.values():
        importlib.import_module(entry['task'].rpartition('.')[0])
    task_refresh_keywords.run()
    tables = set(connection.introspection.table_names())
    missing = [m._meta.label for m in _shipped_models()
               if issubclass(m, BaseModel) and m._meta.managed and m._meta.db_table not in tables]
    assert missing == []


def test_records_of_every_kind_get_their_words_and_are_done():
    _drain()
    records = [_pending(Cash.objects.create(type='cash-in', amount=5, method='check')),
               _pending(Project.objects.create(name='Riverbend trellis')),
               _pending(Contact.objects.create(email='quill@example.com', name_first='Quill')),
               _pending(Action.objects.create(action={'en': 'Call back'}))]
    _drain()
    for record in records:
        refs, pending = _state(record)
        assert refs['keywords'], record
        assert pending is False, record
    assert 'riverbend' in _state(records[1])[0]['keywords']
    assert task_refresh_keywords.run()['processed'] == 0      # nothing is taken up again


def test_a_run_stops_at_its_limit():
    made = [Cash.objects.create(type='cash-in', amount=n + 1) for n in range(3)]
    _drain()                                   # whatever else making them left pending
    for cash in made:
        _pending(cash)
    assert tasks.refresh_keywords_task(limit=2)['processed'] == 2
    assert tasks.refresh_keywords_task(limit=2)['processed'] == 1


def test_only_the_words_change():
    cash = _pending(Cash.objects.create(type='cash-in', amount=5), refs={'tags': ['deposit']})
    Cash.objects.filter(pk=cash.pk).update(version=7)
    _drain()
    refs, _ = _state(cash)
    assert refs['tags'] == ['deposit'] and 'deposit' in refs['keywords']
    assert Cash.objects.get(pk=cash.pk).version == 7


def test_a_record_that_fails_is_named_keeps_its_mark_and_stops_no_other(monkeypatch):
    from apps.core.services import record_keywords
    _drain()
    bad, good = _pending(Cash.objects.create(type='cash-in', amount=1)), _pending(Project.objects.create(name='Riverbend'))
    build = record_keywords.build_keywords_for_record
    monkeypatch.setattr(record_keywords, 'build_keywords_for_record',
                        lambda name, pk: [] if name == 'cash' else build(name, pk))
    with pytest.raises(RuntimeError, match=rf'transactions\.Cash {bad.pk}: no keywords'):
        tasks.refresh_keywords_task()
    assert _state(bad)[1] is True
    assert _state(good)[1] is False


def test_a_model_without_a_table_is_named_and_stops_no_other(monkeypatch):
    _drain()
    good = _pending(Project.objects.create(name='Riverbend'))

    class Tableless(BaseModel):
        class Meta:
            app_label, managed, db_table = 'core', False, 'no_such_table'

    class Registry:
        get_models = staticmethod(lambda: [Tableless, *_shipped_models()])
    monkeypatch.setattr(tasks, 'apps', Registry)
    with pytest.raises(RuntimeError, match='core.Tableless: relation "no_such_table" does not exist'):
        tasks.refresh_keywords_task()
    assert _state(good)[1] is False
