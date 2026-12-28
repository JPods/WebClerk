"""The shipped demo bundle's records load on this tree (w4 report, 2026-12-25).

The bundle was packed in September; since then Contact.dt_joined became a number (UTC epoch ms)
and several columns went (is_deleted everywhere, a document's `sell`, a report's scripts), so
`load_demo_data --data-only` stopped at the first contact and a demo install started empty.
The file is corrected to the schema, and held to it here: a column that changes type or leaves
fails this test until the bundle is packed again.
"""
import json
from pathlib import Path

import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS

BUNDLE = Path(__file__).resolve().parents[1] / 'demo-bundle.json'
NUMBERS = {'BigIntegerField', 'IntegerField', 'PositiveIntegerField', 'SmallIntegerField', 'BigAutoField',
           'AutoField', 'BooleanField', 'FloatField'}


def test_every_value_in_the_bundle_fits_a_column_of_its_model():
    wrong = set()
    for label, rows in json.loads(BUNDLE.read_text())['data'].items():
        fields = {f.attname: f for f in apps.get_model(label)._meta.concrete_fields}
        for row in rows:
            for name, value in row.items():
                if name not in fields:
                    wrong.add(f'{label}.{name}: not a column')
                elif value is None:
                    if not fields[name].null and not fields[name].has_default():
                        wrong.add(f'{label}.{name}: null')
                elif fields[name].get_internal_type() in NUMBERS and isinstance(value, str):
                    wrong.add(f'{label}.{name}: text where a number is stored')
    assert not wrong, sorted(wrong)


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_the_demo_records_load_into_an_installed_database():
    """As install.sh leaves a new database (migrated, definitions in), then the sample company."""
    bundle = json.loads(BUNDLE.read_text())
    _installed()
    call_command('load_demo_data', input=str(BUNDLE), data_only=True)
    for label, rows in bundle['data'].items():
        Model = apps.get_model(label)
        if label in INFRASTRUCTURE_MODELS:                       # an installation's own N30 stands for the demo's
            assert {row['ida'] for row in rows} <= set(Model.objects.values_list('ida', flat=True)), label
            continue
        ids = [row['id'] for row in rows]
        assert Model.objects.filter(pk__in=ids).count() == len(ids), label
    Contact = apps.get_model('core.Contact')
    joined = set(Contact.objects.filter(pk__in=[r['id'] for r in bundle['data']['core.Contact']])
                 .values_list('dt_joined', flat=True))
    assert all(isinstance(v, int) and v > 1_600_000_000_000 for v in joined)      # UTC epoch ms
    assert not Contact.objects.filter(pk__in=[r['id'] for r in bundle['data']['core.Contact']],
                                      password__startswith='pbkdf2').exists()    # no usable login ships
    # A second load changes nothing: every row is already there by its uuid.
    before = {label: apps.get_model(label).objects.count() for label in bundle['data']}
    call_command('load_demo_data', input=str(BUNDLE), data_only=True)
    assert before == {label: apps.get_model(label).objects.count() for label in bundle['data']}


def _installed():
    """As install.sh leaves a new database: its settings, reports, terms, chart and carrier templates."""
    call_command('seed_freshstart')
    call_command('unpack_init_bundle')


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_the_demo_loads_beside_the_terms_chart_and_carriers_install_sh_gives():
    """Its terms, accounts and carriers came with numbers and uuids of their own, so the load was
    refused ("ids [12] are used by other records"), or a second N30 and a second 1000-cash were made."""
    from apps.accounts.models import GlAccount, Term
    from apps.sync.models import Connection
    _installed()
    before = {M: list(M.objects.order_by('pk').values_list('pk', 'uuid', 'ida')) for M in (Term, GlAccount, Connection)}
    assert before[Term] and before[GlAccount] and before[Connection]
    call_command('load_demo_data', input=str(BUNDLE), data_only=True)
    assert before == {M: list(M.objects.order_by('pk').values_list('pk', 'uuid', 'ida')) for M in before}


@pytest.mark.django_db
def test_what_an_installation_lacks_is_loaded_under_a_free_number_and_pointers_follow():
    from apps.core.management.commands.load_demo_data import Command
    from apps.accounts.models import Term
    Term.objects.all().delete()
    mine = Term.objects.create(ida='N30', name='N30')
    other = Term.objects.create(ida='OURS', name='Ours')
    rows, ids = Command._what_this_installation_lacks(Term, [
        {'id': 900001, 'uuid': 'a', 'ida': 'n30'}, {'id': other.pk, 'uuid': 'b', 'ida': 'N45'}])
    assert ids[900001] == mine.pk
    assert [r['ida'] for r in rows] == ['N45'] and rows[0]['id'] == ids[other.pk] == 900002


def _the_books_agree_with_the_documents():
    """Receivables and cash in the journal are those of the journaled invoices and cash, document by document."""
    from apps.accounts.models import GlJournal
    from apps.accounts.services.chart import role_account
    from apps.accounts.services.journalize import ADJUSTMENT_ROLES
    from apps.transactions.models import Cash, Invoice
    posted = {}
    for r in GlJournal.objects.all():
        key = (r.account, r.source_model.removesuffix('_reversal'), r.source_id)
        posted[key] = posted.get(key, 0) + (r.debit or 0) - (r.credit or 0)
    held = lambda account, model: {pk: round(v, 2) for (a, m, pk), v in posted.items() if a == account and m == model and round(v, 2)}
    owed = {i.pk: round(float(i.totals['total']), 2) for i in Invoice.objects.exclude(dt_journaled=0) if float(i.totals.get('total') or 0)}
    paid = {c.pk: round(float(c.signed_amount), 2) for c in Cash.objects.exclude(dt_journaled=0) if c.amount}
    money = {c.pk for c in Cash.objects.all() if c.method not in ADJUSTMENT_ROLES}      # a write-off settles without money
    receivable, cash = role_account('accounts_receivable'), role_account('undeposited_funds')
    assert owed and held(receivable, 'invoice') == owed
    assert paid and held(cash, 'cash') == {pk: amount for pk, amount in paid.items() if pk in money}
    assert held(receivable, 'cash') == {pk: -amount for pk, amount in paid.items() if amount > 0}


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_the_demos_books_balance_after_a_load_a_recalculation_a_ledger_rebuild_and_a_second_load():
    """What was shipped, paid and posted agrees, and still does when each figure is made again."""
    from apps.accounts.models import GlJournal, Ledger
    from apps.accounts.services.ledger_balance import write_cash_ledger
    from apps.accounts.services.terms_ledger import apply_terms_for_invoice
    from apps.core.services.balance_checker import check_balances
    from apps.products.models import InventoryLayer, Item
    from apps.transactions.models import Cash, Invoice
    from apps.transactions.services.cash.cash_pending import refresh_cash_available
    from apps.transactions.services.pricing.totals_compute import recalculate_totals

    def figures():
        found = check_balances()
        assert found['balanced'], (found['counts'], [f['message'] for f in found['findings'][:10]])
        return (sorted((i.pk, *(float(i.totals.get(k) or 0) for k in ('total', 'received', 'adjusted', 'balance')))
                       for i in Invoice.objects.all()),
                sorted((c.pk, float(c.available)) for c in Cash.objects.all()),
                sorted(Ledger.objects.values_list('model_name', 'parent_id', 'dt_due', 'value_original', 'value_available')),
                sorted((i.pk, float((i.quantity or {}).get('on_hand') or 0)) for i in Item.objects.all()),
                sorted((layer.pk, float(layer.remaining_qty())) for layer in InventoryLayer.objects.all()),
                (GlJournal.objects.count(), round(sum(r.debit or 0 for r in GlJournal.objects.all()), 2)))

    _installed()
    call_command('load_demo_data', input=str(BUNDLE))                # with its settings, as add_owner loads it
    loaded = figures()
    assert len(loaded[0]) == 29 and len(loaded[2]) > 40
    assert abs(sum((r.debit or 0) - (r.credit or 0) for r in GlJournal.objects.all())) < 0.005
    _the_books_agree_with_the_documents()
    for pk in Invoice.objects.values_list('pk', flat=True):
        recalculate_totals(pk, 'invoice')
    for cash in Cash.objects.all():
        refresh_cash_available(cash)
    assert figures() == loaded
    for invoice in Invoice.objects.all():
        apply_terms_for_invoice(invoice, replace=True)
    for cash in Cash.objects.all():
        write_cash_ledger(cash)
    assert figures() == loaded
    call_command('load_demo_data', input=str(BUNDLE))
    assert figures() == loaded


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_the_demo_goes_again_whole():
    from apps.core.models.pending import Pending
    from apps.products.models import InventoryLayer, Item
    from apps.transactions.models import Invoice, WorkOrder
    _installed()
    mine = Item.objects.create(ida='MINE', name='Mine')
    call_command('load_demo_data', input=str(BUNDLE), data_only=True)
    call_command('remove_demo_data', source='demo-baseline')
    assert not any(M.objects.exists() for M in (Invoice, InventoryLayer, WorkOrder, Pending))
    assert Item.objects.filter(pk=mine.pk).exists() and not Item.objects.filter(ida='AF-4884').exists()


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_a_database_with_no_posting_roles_is_told_to_be_filled_first():
    from apps.transactions.models import Invoice
    with pytest.raises(CommandError, match='Nothing loaded: this database has no posting roles yet.*unpack_init_bundle'):
        call_command('load_demo_data', input=str(BUNDLE), data_only=True)
    assert not Invoice.objects.exists()


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_the_next_document_of_each_kind_has_a_number_of_its_own():
    """The demo holds payments to 1035-c and work order 1001-wo; its settings said 1029 and 1001 were next."""
    from common.ida import DOCUMENT_SEQUENCES, next_document_ida
    _installed()
    call_command('load_demo_data', input=str(BUNDLE))
    for name in DOCUMENT_SEQUENCES:
        assert not apps.get_model('transactions', name).objects.filter(ida=next_document_ida(name)).exists(), name


def test_the_demos_stock_is_there_before_it_is_sold():
    """The opening count was dated after the sales: a September balance sheet had -4,468.83 of inventory."""
    data = json.loads(BUNDLE.read_text())['data']
    stock = {a['ida'] for a in data['accounts.GlAccount'] if a['used_for'] == 'inventory'}
    held = 0.0
    for row in sorted(data['accounts.GlJournal'], key=lambda r: (r['dt_document'], r['id'])):
        if row['account'] in stock:
            held += (row['debit'] or 0) - (row['credit'] or 0)
            assert held > -0.005, row['ida']
    assert held > 1000
    shelf = {}
    for move in sorted(data['products.InventoryMovement'], key=lambda r: (r['dt_created'], r['id'])):
        layer = move['inventory_layer_id']
        shelf[layer] = shelf.get(layer, 0) + float(move['quantity'])
        assert shelf[layer] > -0.005, move['id']
    invoiced = {r['id']: r['dt_created'] for r in data['transactions.Invoice']}
    assert all(r['dt_created'] >= invoiced[r['invoice_id']] for r in data['transactions.Cash'] if r['invoice_id'])
    assert all(r['dt_document'] == invoiced[r['source_id']] for r in data['accounts.GlJournal'] if r['source_model'] == 'invoice')
