"""The delete door locks the record it removes, and judges that copy (review of merged12, S2: "Delete reads the record without a lock,
so it can race a journalize"). Journalize holds the row lock (verbs._command_record). A delete that read the document just before saw
dt_journaled = 0, passed every guard on its stale copy, waited at the DELETE, and then removed a journalized document whose GL rows
stay. The race is played here in order: another connection journalizes and commits after the door's read and before its lock."""
import threading
import time

import pytest
from django.db import connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import GlJournal
from apps.core.services import delete as delete_door
from apps.core.services.delete import delete_record
from apps.core.services.door import Refused
from apps.transactions.models import Cash
from tests.test_what_keeps_a_document_out_of_the_gl import _document, _post, admin  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


def _elsewhere(work):
    """Another request: its own connection, committed before this returns."""
    failed = []

    def run():
        try:
            work()
        except BaseException as exc:  # noqa: BLE001
            failed.append(exc)
        finally:
            connections.close_all()
    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    assert not failed, failed


@pytest.mark.parametrize('kind', ['invoice', 'receipt', 'cash'])
def test_a_document_journalized_after_the_delete_read_it_is_not_deleted(admin, monkeypatch, kind):  # noqa: F811
    document = _document(kind, 'released')
    found = delete_door._find

    def read_then_journalized(actor, model_cls, model_key, record_id, visible_only):
        stale = found(actor, model_cls, model_key, record_id, visible_only)
        _elsewhere(lambda: _post(admin, kind, type(document).objects.get(pk=document.pk)))
        assert not stale.dt_journaled
        return stale
    monkeypatch.setattr(delete_door, '_find', read_then_journalized)
    with pytest.raises(Refused) as refused:
        delete_record(admin, kind, document.pk)
    assert (refused.value.status, refused.value.code) == (409, 'must_be_reversed'), refused.value.message
    kept = type(document).objects.get(pk=document.pk)
    assert kept.dt_journaled and GlJournal.objects.filter(source_model=kind, source_id=document.pk).exists()


def test_a_delete_that_meets_a_journalize_not_yet_committed_waits_for_it(admin, monkeypatch):  # noqa: F811
    """The two at once. The journalize holds the row and has not committed, so the delete's first read sees nothing posted. It waits
    at the lock, and judges what the journalize wrote. Before, it waited only at its DELETE, and then removed the posted payment."""
    cash = _document('cash', 'released')
    posted, read = threading.Event(), threading.Event()
    failed = []

    def journalize():
        try:
            with transaction.atomic():
                _post(admin, 'cash', Cash.objects.get(pk=cash.pk))
                posted.set()
                assert read.wait(30)
                time.sleep(1)               # the delete is now waiting for this row
        except BaseException as exc:  # noqa: BLE001
            failed.append(exc)
            posted.set()
        finally:
            connections.close_all()
    other = threading.Thread(target=journalize)
    other.start()
    assert posted.wait(30) and not failed, failed
    found = delete_door._find

    def read_while_it_posts(actor, model_cls, model_key, record_id, visible_only):
        stale = found(actor, model_cls, model_key, record_id, visible_only)
        assert not stale.dt_journaled
        read.set()
        return stale
    monkeypatch.setattr(delete_door, '_find', read_while_it_posts)
    try:
        with pytest.raises(Refused) as refused:
            delete_record(admin, 'cash', cash.pk)
    finally:
        read.set()
        other.join()
    assert not failed, failed
    assert (refused.value.status, refused.value.code) == (409, 'must_be_reversed'), refused.value.message
    assert Cash.objects.get(pk=cash.pk).dt_journaled and GlJournal.objects.filter(source_model='cash', source_id=cash.pk).exists()


def test_the_delete_door_takes_the_row_lock_journalize_takes(admin):  # noqa: F811
    document = _document('invoice', 'released')
    with CaptureQueriesContext(connection) as queries:
        delete_record(admin, 'invoice', document.pk)
    table = type(document)._meta.db_table
    locks = [q['sql'] for q in queries if 'FOR UPDATE' in q['sql'] and f'FROM "{table}"' in q['sql']]
    writes = [n for n, q in enumerate(queries) if q['sql'].startswith(('DELETE', 'UPDATE', 'INSERT'))]
    assert locks, 'the invoice row was not locked'
    first_lock = next(n for n, q in enumerate(queries) if q['sql'] == locks[0])
    assert first_lock < writes[0], 'something was written before the invoice was locked'
    assert not type(document).objects.filter(pk=document.pk).exists()


def test_one_gone_between_the_read_and_the_lock_is_not_found(admin, monkeypatch):  # noqa: F811
    document = _document('cash', 'released')
    found = delete_door._find

    def read_then_gone(actor, model_cls, model_key, record_id, visible_only):
        stale = found(actor, model_cls, model_key, record_id, visible_only)
        model_cls.objects.filter(pk=record_id).delete()
        return stale
    monkeypatch.setattr(delete_door, '_find', read_then_gone)
    with pytest.raises(Refused) as refused:
        delete_record(admin, 'cash', document.pk)
    assert (refused.value.status, refused.value.code) == (404, 'not_found')       # as a record that was never there
