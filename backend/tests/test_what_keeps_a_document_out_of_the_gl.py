"""Only a positive status keeps a document out of the GL (Bill, Q823, 2026-12-28: "To block journalizing should
require a positive prohibition such as "no-journal". No missing status value should block work flows. We should also
report to a user trying to journalize documents, the number that have a "no-journal" status")."""
import copy
import json
import time
from importlib import import_module
from pathlib import Path

import pytest

from apps.accounts.models import GlJournal, Term
from apps.accounts.services.journalize_report import executor, post_selected, unposted
from apps.core.models import Setting
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Receipt, ReceiptLine, WorkOrder, WorkOrderLine
from apps.transactions.services import journal_blocks
from apps.transactions.services.validate_status import COMPLETING, NEGATING

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
BACKEND = Path(__file__).resolve().parents[1]
DAY = 86_400_000


@pytest.fixture
def admin(django_user_model):
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    user = django_user_model.objects.create_superuser(
        email='held@example.com', password=None, name_first='He', name_last='Ld', username='')
    return Actor(user=user, kind='user', source='command')


def _document(kind, status=''):
    """A document of the kind with something to post, at ``status``."""
    if kind == 'invoice':
        doc = Invoice.objects.create(customer_id=Customer.objects.create(company='Held Buyer').pk, terms='N30',
                                     finance={'sales_tax_rate': 0}, totals={'total': 10})
        InvoiceLine.objects.create(invoice=doc, quantity={'staged': 1, 'active': 1}, price={'unit': 10, 'amount': 10})
    elif kind == 'cash':
        doc = Cash.objects.create(type='cash-in', amount=25, method='check')
    elif kind == 'receipt':
        doc = Receipt.objects.create(vendor_id=Vendor.objects.create(company='Held Seller').pk, terms='N30')
        ReceiptLine.objects.create(receipt=doc, quantity={'staged': 1, 'active': 1}, cost={'unit': 10},
                                   item={'description': 'part'})
    else:
        doc = WorkOrder.objects.create()
        line = WorkOrderLine.objects.create(workorder=doc, line_type='consume', item={'description': 'labor'},
                                            quantity={'active': 1, 'staged': 1})
        WorkOrderLine.objects.filter(pk=line.pk).update(events=[{'id': 'e1', 'kind': 'draw', 'qty': 1, 'cost': 5}])
    type(doc).objects.filter(pk=doc.pk).update(status=status)
    doc.refresh_from_db()
    return doc


def _post(actor, kind, doc):
    out = run_command(actor, 'journalize', kind, doc.pk, {})
    doc.refresh_from_db()
    return out


def _refused(actor, kind, doc):
    with pytest.raises(Refused) as refused:
        run_command(actor, 'journalize', kind, doc.pk, {})
    doc.refresh_from_db()
    assert not doc.dt_journaled and not GlJournal.objects.filter(source_model=kind, source_id=doc.pk).exists()
    return refused.value


def test_several_held_documents_are_each_said_to_be_held(admin):
    """Browser pass m21, defect 20: with two invoices held the page said "2 invoices are not posted, status
    'no-journal': a person holds it out of the GL." The reason is written of one document, so of several it is said
    of each; of one it reads as before."""
    _document('invoice', 'no-journal')
    one = unposted('invoice')['held'][0]['message']
    assert one.startswith("1 invoice is not posted, status 'no-journal': a person holds it out of the GL. To post it, ")
    _document('invoice', 'no-journal')
    two = unposted('invoice')['held'][0]['message']
    assert two.startswith("2 invoices are not posted, status 'no-journal', each because a person holds it out of the GL. "
                          "To post one, ")


# ── a blank status never blocks ──

@pytest.mark.parametrize('status', ['', None])
@pytest.mark.parametrize('kind', journal_blocks.KINDS)
def test_a_document_without_a_status_posts(admin, kind, status):
    doc = _document(kind, status)
    [row] = [r for r in unposted(kind)['rows'] if r['id'] == doc.pk]
    assert row['waiting'] == ''
    assert _post(admin, kind, doc)['created'] and doc.dt_journaled


def test_an_invoice_made_with_new_posts_and_says_it_released_it(admin):
    made = save_record(admin, {}, model_key='invoice').obj
    buyer = Customer.objects.create(company='New Buyer')
    save_record(admin, {'id': made.pk, 'customer': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0},
                        'lines': [{'item': {'description': 'Work'}, 'quantity': {'active': 1}, 'price': {'unit': 100}}]},
                model_key='invoice')
    made.refresh_from_db()
    assert (made.status or '') in ('', 'new')                  # saving it released nothing
    out = _post(admin, 'invoice', made)
    assert made.dt_journaled and made.status == 'released'
    assert any('released and posted' in m for m in out['messages'])


@pytest.mark.parametrize('status', ['new', 'draft', 'open', 'pending', 'approved', 'partial', 'a word of our own'])
def test_a_status_that_prohibits_nothing_posts(admin, status):
    doc = _document('invoice', status)
    assert _post(admin, 'invoice', doc)['created'] and doc.dt_journaled


# ── planned is no block: posting releases it (Bill, Q826) ──

@pytest.mark.parametrize('kind', journal_blocks.KINDS)
def test_a_planned_document_is_released_by_its_post_and_the_page_says_so(admin, kind):
    """A workorder too, since Q832."""
    doc = _document(kind, 'planned')
    report = unposted(kind)
    [row] = [r for r in report['rows'] if r['id'] == doc.pk]
    assert row['waiting'] == '' and not any(h['count'] for h in report['held'])
    assert report['planned']['count'] == 1
    assert 'released by posting' in report['planned']['message'] and 'releases this planned' in row['note']
    out = _post(admin, kind, doc)
    assert out['created'] and doc.dt_journaled and doc.status == 'released'
    assert any('was planned: released and posted' in m for m in out['messages'])
    assert unposted(kind)['planned']['count'] == 0


def test_the_planned_count_is_information_beside_the_refusals(admin):
    for status in ('planned', 'Planned', 'no-journal', 'released'):
        _document('invoice', status)
    report = unposted('invoice')
    assert report['planned'] == {'count': 2, 'message': '2 planned invoices will be released by posting.'}
    assert [(h['status'], h['count']) for h in report['held']] == [('no-journal', 1)] and report['total'] == 3
    with pytest.raises(Refused):
        executor('invoice')({'held': 'planned'}, admin)


# ── what does block, and only this ──

EXPECTED = {'no-journal': journal_blocks.KINDS, 'signoff-request': journal_blocks.KINDS,
            'void': ('invoice', 'cash'), 'delete': ('invoice', 'cash'), 'canceled': ('invoice', 'cash'), 'on-hold': journal_blocks.KINDS,      # Bill, Q873: on-hold and no-journal hold all four
            'consigned': ('invoice',), 'deferred': ('invoice',), 'failed': ('cash',)}


def test_the_list_is_these():
    """And the hand lock, which is no status: test_journalize_holds_a_locked_document.py."""
    assert ({status: block['kinds'] for status, block in journal_blocks.BLOCKS.items()}
            == {**EXPECTED, 'locked': ('invoice', 'receipt')})


@pytest.mark.parametrize('kind,status', [(k, s) for s, kinds in EXPECTED.items() for k in kinds])
def test_each_blocks_at_every_door_with_what_to_do(admin, kind, status):
    from apps.transactions.services.journal_preview import poster, preview_for
    doc = _document(kind, status)
    if status == 'deferred':
        Invoice.objects.filter(pk=doc.pk).update(dt_needed=int(time.time() * 1000) + DAY)
    refused = _refused(admin, kind, doc)
    assert (refused.status, refused.code, refused.details['status']) == (409, 'journal_held', status)
    assert status in refused.message and journal_blocks.to_post(kind, status) in refused.message
    assert poster(kind)(doc.pk)['held'] == status                         # the service itself, whoever calls it
    preview = preview_for(kind, doc.pk)
    assert preview['held'] == status and not preview['entries'] and status in preview['note']
    assert doc.pk not in {r['id'] for r in unposted(kind)['rows']}
    [row] = unposted(kind, held=status)['rows']
    assert row['id'] == doc.pk and row['waiting'] == refused.message


@pytest.mark.parametrize('kind', journal_blocks.KINDS)
def test_the_way_out_names_released_and_every_list_has_it(kind):
    [config] = [s['config'] for s in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']
                if s.get('purpose') == 'wc:model' and s.get('parent_model') == kind]
    listed = [o['value'] for o in config['selectlists']['status']]
    assert listed.count('released') == listed.count('signoff-request') == 1
    for block in journal_blocks.for_kind(kind):
        assert 'released' in block['to_post'] or block['status'] == 'locked', block


def test_a_deferred_invoice_posts_from_its_needed_date(admin):
    doc = _document('invoice', 'deferred')
    Invoice.objects.filter(pk=doc.pk).update(dt_needed=int(time.time() * 1000) - DAY)
    assert not any(h['count'] for h in unposted('invoice')['held'])
    _post(admin, 'invoice', doc)
    assert doc.dt_journaled


@pytest.mark.parametrize('status', ['void', 'canceled', 'delete'])
def test_a_workorder_that_ended_is_held_and_released_posts(admin, status):
    """One that ends gives its goods back, so it posts nothing (Bill, 2026-12-29). One that ended before that and still holds them is set
    back to released, as the refusal says, and posts what moved."""
    doc = _document('workorder', status)
    refused = _refused(admin, 'workorder', doc)
    assert refused.code == 'journal_held' and 'set its status to released' in refused.message
    type(doc).objects.filter(pk=doc.pk).update(status='released')
    assert _post(admin, 'workorder', doc)['created'] == 2 and doc.dt_journaled


@pytest.mark.parametrize('status', [*sorted(NEGATING), ' Void '])
def test_a_receipt_that_ended_is_held_at_every_door_and_released_posts(admin, status):
    from apps.transactions.services.journal_preview import poster, preview_for
    doc, word = _document('receipt', status), status.strip().lower()
    refused = _refused(admin, 'receipt', doc)
    assert (refused.code, refused.details['status']) == ('journal_held', word) and 'make a new receipt' in refused.message
    assert poster('receipt')(doc.pk)['held'] == preview_for('receipt', doc.pk)['held'] == word
    assert doc.pk not in {r['id'] for r in unposted('receipt')['rows']}
    assert [r['id'] for r in unposted('receipt', held=word)['rows']] == [doc.pk]
    type(doc).objects.filter(pk=doc.pk).update(status='released')           # its goods did come in
    assert _post(admin, 'receipt', doc)['created'] == 2


@pytest.mark.parametrize('status', [*sorted(COMPLETING), ' Closed '])
@pytest.mark.parametrize('kind', ['receipt', 'workorder'])
def test_one_that_finished_normally_posts(admin, kind, status):
    """A receipt that was closed or archived with its goods in was held out of the GL as if it had been voided."""
    doc = _document(kind, status)
    assert journal_blocks.blocked_by(doc, kind) == '' and _post(admin, kind, doc)['created'] and doc.dt_journaled


# ── a card outcome nobody knows is no block by its status ──

def test_a_refund_with_no_answer_leaves_its_payment_postable(admin):
    """The money came and stands; the refund posts when it is recorded (Q789, Q814)."""
    cash = Cash.objects.create(type='cash-in', amount=25, method='card', gateway='spreedly', purpose='payment',
                               gateway_transaction_id='t1', status='refund-unknown')
    assert journal_blocks.blocked_by(cash, 'cash') == ''
    assert _post(admin, 'cash', cash)['created'] == 2 and cash.dt_journaled and cash.status == 'refund-unknown'


@pytest.mark.parametrize('status,says', [('charge-unknown', 'Settle charge'), ('processing', 'Settle charge'),
                                         ('new', 'has not been charged')])
def test_a_card_payment_with_no_money_yet_is_refused_in_words(admin, status, says):
    """No block by its status, as refund-unknown: it has no amount to post, and is not stamped. The Journalize page
    showed the word skipped_payservice, and the command answered that it had posted 0 rows."""
    cash = Cash.objects.create(type='cash-in', amount=0, method='card', gateway='spreedly', purpose='connection-payservice',
                               status=status, metadata={'payservice': {'charge': '25'}})
    assert journal_blocks.blocked_by(cash, 'cash') == ''
    [row] = unposted('cash')['rows']
    assert says in row['waiting'] and 'no money to post' in row['waiting'] and 'payservice' not in row['waiting']
    refused = _refused(admin, 'cash', cash)
    assert (refused.status, refused.code, refused.message) == (409, 'card_not_charged', row['waiting'])
    assert 'Journalized' not in json.dumps(cash.comments)


# ── a sign-off is waited for, and let go by a person (Bill, Q827) ──

def test_the_report_counts_what_awaits_signoff_by_its_own_number(admin):
    for status in ('signoff-request', 'signoff-request', 'no-journal', 'released'):
        _document('invoice', status)
    report = unposted('invoice')
    assert [(h['status'], h['count']) for h in report['held']] == [('no-journal', 1), ('signoff-request', 2)]
    assert report['held'][1]['message'] == ("2 invoices are not posted, status 'signoff-request', each because it awaits sign-off. "
                                            "To post one, when it is signed off, set its status to released, then journalize.")
    assert report['total'] == 1


@pytest.mark.parametrize('kind', journal_blocks.KINDS)
def test_the_way_out_of_a_signoff_request_is_a_save_of_its_status(admin, kind):
    doc = _document(kind, 'signoff-request')
    _refused(admin, kind, doc)
    save_record(admin, {'id': doc.pk, 'status': 'released'}, model_key=kind)
    assert _post(admin, kind, doc)['created'] and doc.dt_journaled and doc.status == 'released'


# ── the counts ──

def _mixed():
    return {name: _document('invoice', status) for name, status in (
        ('blank', ''), ('released', 'released'), ('held', 'no-journal'), ('held_too', 'no-journal'), ('void', 'void'))}


def test_a_run_posts_the_rest_and_counts_what_a_status_held(admin):
    docs = _mixed()
    out = post_selected(admin, 'invoice', [d.pk for d in docs.values()])
    assert {p['id'] for p in out['posted']} == {docs['blank'].pk, docs['released'].pk}
    assert {r['code'] for r in out['refused']} == {'journal_held'} and len(out['refused']) == 3
    assert [(h['status'], h['count']) for h in out['held']] == [('no-journal', 2), ('void', 1)]
    assert out['held'][0]['message'].startswith("2 invoices are not posted, status 'no-journal'")
    assert 'set its status to released' in out['held'][0]['message']


def test_a_run_counts_the_period_it_worked_in_not_only_what_was_ticked(admin):
    docs = _mixed()
    Invoice.objects.filter(pk=docs['held_too'].pk).update(dt_created=1_790_000_000_000)
    ticked = [docs['released'].pk]
    held = lambda **kw: [(h['status'], h['count']) for h in post_selected(admin, 'invoice', ticked, **kw)['held']]  # noqa: E731
    assert held() == [('no-journal', 0)]                   # the ids alone: none of them is held
    assert held(period={}) == [('no-journal', 2), ('void', 1)]
    assert held(period={'begin': 1_791_000_000_000}) == [('no-journal', 1), ('void', 1)]


def test_the_report_counts_them_apart_and_lists_them_when_asked(admin):
    docs = _mixed()
    report = executor('invoice')({}, admin)
    assert {r['id'] for r in report['rows']} == {docs['blank'].pk, docs['released'].pk} and report['total'] == 2
    assert {h['status']: h['count'] for h in report['held']} == {'no-journal': 2, 'void': 1}
    listed = executor('invoice')({'held': 'no-journal'}, admin)
    assert {r['id'] for r in listed['rows']} == {docs['held'].pk, docs['held_too'].pk} and listed['showing_held'] == 'no-journal'
    with pytest.raises(Refused) as refused:
        executor('invoice')({'held': 'released'}, admin)
    assert refused.value.code == 'held_unknown'


def test_the_period_close_counts_them_apart():
    from apps.accounts.services.period_close import _warnings, not_journalized
    docs = _mixed()
    found = not_journalized(int(time.time() * 1000) + DAY)
    assert {d['id'] for d in found['documents']} == {docs['blank'].pk, docs['released'].pk} and found['count'] == 2
    assert [(h['model'], h['status'], h['count']) for h in found['held'] if h['count']] == [('invoice', 'no-journal', 2), ('invoice', 'void', 1)]
    said = _warnings('2026-12-28', {}, found)
    assert 'not journalized yet: 2.' in said[0] and "status 'no-journal'" in said[1]


def test_the_rules_endpoint_says_which_statuses_block(client, admin):
    from rest_framework.test import APIClient
    api = APIClient()
    api.force_authenticate(admin.user)
    doc = _document('invoice', 'no-journal')
    get = lambda path: api.get(path, HTTP_HOST='localhost').json()['data']  # noqa: E731
    said = get(f'/wcapi/invoice/fields/?id={doc.pk}')
    assert said['journal_held'] == 'no-journal' and said['journal_blocks'] == journal_blocks.for_kind('invoice')
    assert get('/wcapi/quote/fields/')['journal_blocks'] == []


# ── there and back ──

def test_unjournalize_then_hold_then_let_go(admin):
    doc = _document('invoice', 'released')
    _post(admin, 'invoice', doc)
    run_command(admin, 'unjournalize', 'invoice', doc.pk, {'reason': 'consigned, not sold'})
    Invoice.objects.filter(pk=doc.pk).update(status='no-journal')
    with pytest.raises(Refused) as refused:
        run_command(admin, 'journalize', 'invoice', doc.pk, {})
    assert refused.value.code == 'journal_held'
    Invoice.objects.filter(pk=doc.pk).update(status='released')
    assert _post(admin, 'invoice', doc)['created'] and doc.dt_journaled
    rows = GlJournal.objects.filter(source_id=doc.pk, source_model='invoice')
    assert rows.count() == 4                                               # posted, reversed apart, posted again


def test_a_held_invoice_posts_once_let_go_and_can_be_held_again(admin):
    doc = _document('invoice', 'no-journal')
    _refused(admin, 'invoice', doc)
    Invoice.objects.filter(pk=doc.pk).update(status='')
    _post(admin, 'invoice', doc)
    assert doc.dt_journaled
    run_command(admin, 'unjournalize', 'invoice', doc.pk, {'reason': 'hold it again'})
    Invoice.objects.filter(pk=doc.pk).update(status='no-journal')
    assert unposted('invoice')['held'][0]['count'] == 1


# ── it holds the document out of the GL and changes nothing else ──

def test_no_journal_changes_no_receivable_no_stock_and_no_balance(admin):
    from apps.accounts.models import Ledger
    from apps.products.models import Item
    from tests.test_stock_layers_follow_sales import _line, _stocked
    item, _ = _stocked()
    seen = {}
    for status in ('released', 'no-journal'):
        before = Item.objects.get(pk=item.pk).quantity['on_hand']
        buyer = Customer.objects.create(company=f'Buyer {status}')
        doc = Invoice.objects.create(customer_id=buyer.pk, terms='N30', status=status, finance={'sales_tax_rate': 0})
        _line(doc, item, 2)
        doc.refresh_from_db()
        buyer.refresh_from_db()
        assert doc.status == status
        seen[status] = (doc.totals, before - Item.objects.get(pk=item.pk).quantity['on_hand'],
                        list(Ledger.objects.filter(parent_id=doc.pk).values_list('model_name', 'value_original', 'value_available')),
                        buyer.financial['customer']['balances'], buyer.financial['summary']['receivable'])
    assert seen['no-journal'] == seen['released']
    assert seen['released'][1] == 2 and seen['released'][2] and seen['released'][4] == 20


def test_paying_a_held_invoice_does_not_let_it_go(admin):
    from apps.transactions.services.pricing.totals_compute import update_received
    doc = _document('invoice', 'no-journal')
    update_received(doc, 10)
    doc.refresh_from_db()
    assert doc.totals['cash_state'] == 'paid' and doc.status == 'no-journal'


# ── the lists ──

@pytest.mark.parametrize('name', ['init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json'])
def test_each_shipped_list_holds_no_journal(name):
    found = 0
    for setting in json.loads((BACKEND / name).read_text())['settings']:
        if setting.get('purpose') == 'wc:model' and setting.get('parent_model') in journal_blocks.KINDS:
            values = [o['value'] for o in setting['config']['selectlists']['status']]
            assert values.count('no-journal') == 1, setting['parent_model']
            found += 1
    assert found == len(journal_blocks.KINDS)


def test_an_installed_list_gains_it_once_and_keeps_its_own(admin):
    migration = import_module('apps.transactions.migrations.0092_no_journal_is_a_status')
    from django.apps import apps
    theirs = [{'label': 'Ours', 'value': 'ours'}, {'label': 'Let go', 'value': 'released'}]
    Setting.objects.filter(purpose='wc:model', parent_model__in=('invoice', 'cash')).delete()
    make = lambda model, config: Setting.authorized_create(  # noqa: E731
        name=f'{model} def', parent_model=model, purpose='wc:model', scope='system', config=config)
    invoice = make('invoice', {'selectlists': {'status': copy.deepcopy(theirs)}, 'mine': 1})
    cash = make('cash', {'selectlists': {'status': []}})
    for _ in range(2):
        migration.add(apps, None)
        invoice.refresh_from_db()
        cash.refresh_from_db()
        assert invoice.config['selectlists']['status'] == [*theirs, {'label': 'no-journal', 'value': 'no-journal'}]
        assert invoice.config['mine'] == 1 and cash.config['selectlists']['status'] == []
