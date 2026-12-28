"""What was applied travels with what it was applied to (review of the packer, 1).

An invoice's received, a cash's available and a sale's cost of goods are recomputed from applied
Pendings and unposted movements. Loaded without them, the first recalculation reopens a paid
invoice and the sale posts no cost."""
import json
import uuid
from decimal import Decimal

import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from apps.core.services.package_manifest import stamp
from apps.accounts.models import Ledger
from apps.core.models.pending import Pending
from apps.core.services.balance_checker import check_balances
from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS, OPERATIONS_BUNDLE_MODELS
from apps.orgs.models import OrgBase
from apps.products.models import InventoryLayer, Item
from apps.products.models.inventory_layer import InventoryMovement
from apps.transactions.models import Cash, Invoice, Receipt
from tests.test_deficit_fill import _item, _net, _receive
from tests.test_stock_layers_follow_sales import _invoice, _line

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts', 'demo_data')]
COGS = '5000-cost_of_goods_sold'


@pytest.fixture
def books():
    """10 spans received at 4.00 (15.00 of the 40.00 paid); 3 sold at 10.00, paid in full from 50.00."""
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    from apps.transactions.services.cash.cash_pending_receipt import apply_cash_to_receipt
    item = _item()
    receipt = _receive(item, 10, 4.0)
    invoice = _invoice(terms='N30')
    _line(invoice, item, 3)
    money_in = Cash.objects.create(amount=Decimal('50'), available=Decimal('50'), status='complete', method='check',
                                   customer_id=invoice.customer_id)
    apply_cash_to_invoice(money_in.pk, invoice.pk, Decimal('30'))
    money_out = Cash.objects.create(type='cash-out', amount=Decimal('15'), available=Decimal('15'), status='complete', method='check',
                                    vendor_id=receipt.vendor_id or receipt.purchase.vendor_id)
    apply_cash_to_receipt(money_out.pk, receipt.pk, Decimal('15'))
    return {'item': item.pk, 'receipt': receipt.pk, 'invoice': invoice.pk, 'in': money_in.pk, 'out': money_out.pk}


def _figures(ids):
    invoice, receipt = Invoice.objects.get(pk=ids['invoice']), Receipt.objects.get(pk=ids['receipt'])
    item = Item.objects.get(pk=ids['item'])
    return {
        'invoice': {k: float(invoice.totals.get(k) or 0) for k in ('total', 'received', 'adjusted', 'balance')},
        'receipt': {k: float(receipt.totals.get(k) or 0) for k in ('total', 'paid', 'balance')},
        'cash': [float(Cash.objects.get(pk=ids[k]).available) for k in ('in', 'out')],
        'stock': {k: float(v or 0) for k, v in item.quantity.items()},
        'shelf': [float(layer.remaining_qty()) for layer in InventoryLayer.objects.filter(item_id=ids['item'])],
        'ledger': sorted((r.model_name, r.source, r.parent_id, r.org_id, float(r.value_original),
                          float(r.value_available), r.dt_due) for r in Ledger.objects.all()),
        'owed': [OrgBase.objects.get(pk=pk).financial['common']['net_balance']
                 for pk in (invoice.customer_id, receipt.vendor_id)],
        'findings': sorted((f['check'], f['record_id']) for f in check_balances()['findings']),
    }


def _pack(tmp_path, tag='operations-test'):
    out = tmp_path / 'operations.json'
    call_command('pack_demo_bundle', '--all', '--models', 'operations', '--demo-source', tag, '--output', str(out))
    return out


def _empty():
    """The bundle's tables emptied in one go; foreign keys are asked again when the test ends."""
    with connection.cursor() as cursor:
        cursor.execute('SET CONSTRAINTS ALL DEFERRED')
        for label in dict.fromkeys(['accounts.Ledger', 'core.Pending', 'products.InventoryMovement',
                                    *OPERATIONS_BUNDLE_MODELS]):
            if label not in INFRASTRUCTURE_MODELS:
                cursor.execute(f'DELETE FROM {apps.get_model(label)._meta.db_table}')


def test_the_figures_hold_when_recalculated_after_a_load(books, tmp_path):
    from apps.accounts.services.journalize import journalize_invoice
    from apps.transactions.services.cash.cash_pending import refresh_cash_available
    from apps.transactions.services.pricing.totals_compute import recalculate_totals
    before = _figures(books)
    assert before['invoice'] == {'total': 30.0, 'received': 30.0, 'adjusted': 0.0, 'balance': 0.0}
    assert before['receipt'] == {'total': 40.0, 'paid': 15.0, 'balance': 25.0}
    assert before['cash'] == [20.0, 0.0] and before['stock']['on_hand'] == 7.0 and before['shelf'] == [7.0]
    assert before['findings'] == []
    assert {r[0] for r in before['ledger']} == {'invoice', 'receipt', 'cash'} and before['owed'] == [-20.0, -25.0]

    out = _pack(tmp_path)
    _empty()
    assert not Pending.objects.exists() and not Invoice.objects.exists()
    call_command('load_demo_data', input=str(out), data_only=True)
    assert _figures(books) == before
    recalculate_totals(books['invoice'], 'invoice')
    recalculate_totals(books['receipt'], 'receipt')
    for key in ('in', 'out'):
        refresh_cash_available(Cash.objects.get(pk=books[key]))
    assert _figures(books) == before

    assert journalize_invoice(books['invoice']).get('created')
    assert _net(COGS, ('invoice', books['invoice'])) == 12.0          # 3 at the layer's 4.00


def test_a_report_this_installation_has_is_not_judged_by_the_file(tmp_path):
    """It is kept as it is here and never written. Some shipped reports hold keys no schema declares, so
    a dataset packed from an installation was refused by the next one for reports both already had."""
    from apps.core.models import Report
    here = Report.objects.create(ida='RPT-SHIPPED', name='Shipped')
    Report.objects.filter(pk=here.pk).update(config={'document_type': 'invoice'})
    out = _pack(tmp_path)
    call_command('load_demo_data', input=str(out), data_only=True)
    assert Report.objects.filter(ida='RPT-SHIPPED').count() == 1
    Report.objects.all().delete()
    with pytest.raises(CommandError, match='config.document_type'):      # one it lacks is still held to the schema
        call_command('load_demo_data', input=str(out), data_only=True)


def test_the_journal_is_tagged_and_goes_with_its_dataset(books, tmp_path):
    out = _pack(tmp_path)
    _empty()
    call_command('load_demo_data', input=str(out), data_only=True)
    assert Pending.objects.exists() and InventoryMovement.objects.exists()
    assert {p.config['demo_source'] for p in Pending.objects.all()} == {'operations-test'}
    mine = Pending.objects.create(purpose='sync-bundle-out', name='mine')
    call_command('remove_demo_data', source='operations-test')
    assert [p.pk for p in Pending.objects.all()] == [mine.pk] and not InventoryMovement.objects.exists()


@pytest.mark.parametrize('purpose, changes', [('cash-application', {'state': 'pending', 'amount': 5}),
                                              ('inventory-qty-change', {'on_hand': 1})])
def test_packing_stops_at_work_still_waiting(tmp_path, purpose, changes):
    waiting = Pending.objects.create(purpose='log-write', model_name='item', record_id='1')
    Pending.objects.filter(pk=waiting.pk).update(purpose=purpose, changes=changes, dt_processed=0)
    with pytest.raises(CommandError, match=rf'waiting to be applied.*{waiting.pk} \({purpose}'):
        _pack(tmp_path)
    assert not (tmp_path / 'operations.json').exists()


def test_other_kinds_of_work_are_left_behind_and_a_shortage_is_kept(tmp_path):
    kept = Pending.objects.create(purpose='inventory-deficit', model_name='item', record_id='1',
                                  changes={'deficit_qty': 2})
    left = Pending.objects.create(purpose='log-write', model_name='item', record_id='1')
    Pending.objects.filter(pk=left.pk).update(purpose='sync-bundle-out')
    assert [r['id'] for r in json.loads(_pack(tmp_path).read_text())['data']['core.Pending']] == [kept.pk]


@pytest.mark.parametrize('row', [{'purpose': 'sync-bundle-out', 'dt_processed': 0},
                                 {'purpose': 'cash-application', 'dt_processed': 0, 'changes': {'state': 'pending'}}])
def test_a_file_cannot_plant_work_to_be_done(tmp_path, row):
    path = tmp_path / 'planted.json'
    path.write_text(json.dumps({'mode': 'preserve_ids', 'demo_source_tag': 'planted', 'models': ['core.Pending'], 'data': {
        'core.Pending': [{'id': 990001, 'uuid': str(uuid.uuid4()), **row}]}}))
    stamp(path, commit='')
    with pytest.raises(CommandError, match='is work to do, not history'):
        call_command('load_demo_data', input=str(path), data_only=True)
    assert not Pending.objects.filter(pk=990001).exists()


def _rows():
    return sorted(Ledger.objects.values_list('pk', 'model_name', 'parent_id', 'value_available'))


def test_the_ledger_is_made_from_the_documents_and_a_second_load_adds_nothing(books, tmp_path):
    """The rows are an echo: changed terms are changed instalments, and never a second set."""
    from apps.accounts.models import Term
    out = _pack(tmp_path)
    bundle = json.loads(out.read_text())
    assert 'accounts.Ledger' not in bundle['data']
    Term.objects.create(ida='HALVES', name='Halves', is_active=True, period_count=2, days_in_period=30)
    [invoice] = [r for r in bundle['data']['transactions.Invoice'] if r['id'] == books['invoice']]
    invoice['terms'] = 'HALVES'
    out.write_text(json.dumps(bundle))
    stamp(out, commit='')
    _empty()
    call_command('load_demo_data', input=str(out), data_only=True)
    first = _rows()
    assert len([r for r in first if r[1] == 'invoice']) == 2 and not check_balances()['findings']
    call_command('load_demo_data', input=str(out), data_only=True)
    assert _rows() == first and _figures(books)['owed'] == [-20.0, -25.0]


def test_terms_that_name_no_term_refuse_the_load(books, tmp_path):
    out = _pack(tmp_path)
    bundle = json.loads(out.read_text())
    for row in bundle['data']['transactions.Invoice']:
        row['terms'] = 'net30'
    out.write_text(json.dumps(bundle))
    stamp(out, commit='')
    _empty()
    with pytest.raises(CommandError, match=rf"no ledger can be made. Invoice {books['invoice']}: .*net30"):
        call_command('load_demo_data', input=str(out), data_only=True)
    assert not Invoice.objects.exists() and not Item.objects.exists()


def test_a_bundle_half_here_is_not_filled_in(books, tmp_path):
    from apps.transactions.models import Project
    gone, kept = Project.objects.create(name='Gone'), Project.objects.create(name='Kept')
    out = _pack(tmp_path)
    Project.objects.filter(pk=gone.pk).delete()
    before = _rows()
    with pytest.raises(CommandError, match=rf'and 1 are not: transactions.Project {gone.pk}'):
        call_command('load_demo_data', input=str(out), data_only=True)
    assert not Project.objects.filter(pk=gone.pk).exists() and _rows() == before
