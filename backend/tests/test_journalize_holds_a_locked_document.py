"""A document a person locked by hand is not offered as ready by Journalize: posting it is refused until it is unlocked.
Its lock is asked in the one list of what keeps a document out of the GL (journal_blocks), for one document and for a
count alike."""
import pytest

from apps.accounts.services.journalize_report import executor, post_selected, unposted
from apps.core.services.door import Actor
from apps.core.services.verbs import run_command
from apps.transactions.services import document_lock, journal_blocks
from tests.test_what_keeps_a_document_out_of_the_gl import _document, _post, _refused, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
KINDS = ('invoice', 'receipt')


def _lock(actor, kind, doc):
    run_command(actor, 'lock', kind, doc.pk, {'reason': 'disputed'})
    doc.refresh_from_db()


def test_the_kinds_are_those_that_can_be_locked():
    assert set(KINDS) == set(journal_blocks.BLOCKS['locked']['kinds']) == set(journal_blocks.KINDS) & set(document_lock.LOCKABLE_MODELS)


@pytest.mark.parametrize('kind', KINDS)
def test_it_is_held_with_its_own_count_and_not_ready(admin, kind):  # noqa: F811
    free, locked, no_journal = _document(kind, 'released'), _document(kind, 'planned'), _document(kind, 'no-journal')
    _lock(admin, kind, locked)
    report = executor(kind)({}, admin)
    assert [r['id'] for r in report['rows']] == [free.pk] and report['ready'] == 1
    assert {h['status']: h['count'] for h in report['held']} == {'no-journal': 1, 'locked': 1}
    [said] = [h['message'] for h in report['held'] if h['status'] == 'locked']
    assert said.startswith(f'1 {kind} is not posted, locked:') and 'unlock it first' in said
    listed = executor(kind)({'held': 'locked'}, admin)['rows']
    assert [r['id'] for r in listed] == [locked.pk] and 'unlock it first' in listed[0]['waiting'] and not listed[0]['preview']


@pytest.mark.parametrize('kind', KINDS)
def test_a_run_refuses_and_counts_it_and_it_posts_once_unlocked(admin, kind):  # noqa: F811
    doc = _document(kind, 'released')
    _lock(admin, kind, doc)
    answer = post_selected(admin, kind, [doc.pk])
    assert [r['code'] for r in answer['refused']] == ['document_locked'] and not answer['posted']
    assert {h['status']: h['count'] for h in answer['held']} == {'no-journal': 0, 'locked': 1}
    run_command(admin, 'unlock', kind, doc.pk, {'reason': 'settled'})
    assert [r['id'] for r in unposted(kind)['rows']] == [doc.pk]
    assert _post(admin, kind, doc)['created'] and doc.dt_journaled


@pytest.mark.parametrize('kind', KINDS)
def test_the_lock_is_asked_and_not_the_word_in_status(admin, kind):  # noqa: F811
    """One document and a count agree, whatever the status says and whatever is where the lock would be."""
    lock = {'dt': 1, 'by': {'name': 'Bo'}, 'reason': 'x'}
    made = {}
    for name, status, health in (('paid', 'paid', {'lock': lock}), ('held twice', 'no-journal', {'lock': lock}),
                                 ('word only', 'locked', {}), ('empty', 'released', {'lock': {}}),
                                 ('null', 'released', {'lock': None}), ('once', 'released', {'lock_history': [lock]})):
        doc = _document(kind, status)
        type(doc).objects.filter(pk=doc.pk).update(metadata={'health': health})
        doc.refresh_from_db()
        made[name] = doc
    rows = type(doc).objects.all()
    assert {n for n, d in made.items() if journal_blocks.blocked_by(d, kind) == 'locked'} == {'paid', 'held twice'}
    assert set(journal_blocks.held(rows, kind, 'locked')) == {made['paid'], made['held twice']}
    assert set(journal_blocks.postable(rows, kind)) == {made[n] for n in ('word only', 'empty', 'null', 'once')}
    assert {h['status']: h['count'] for h in journal_blocks.counts(rows, kind)} == {'no-journal': 0, 'locked': 2}


def test_our_own_code_does_not_post_it_either(admin):  # noqa: F811
    invoice = _document('invoice', 'released')
    _lock(admin, 'invoice', invoice)
    assert _refused(Actor.system('test'), 'invoice', invoice).code == 'journal_held'
