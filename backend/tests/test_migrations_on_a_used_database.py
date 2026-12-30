"""Every recent data migration, run on rows that give it work.

A test database is empty, so migrating one proves only that a data step can find nothing to do. Core
0105 passed every suite and stopped on a copy of a real database: its loop overwrote its timestamp with
a role's access (42b663a4). Its own tests gave it work, but handed it today's models, whose save stamps
dt_created itself and hid the fault; migrate uses the models as they were, with no save of ours. So each
step here runs on rows as they stood before it, with the models as they were (MigrationLoader, as
test_small_sting_payable does), and twice.

What other files already hold is not repeated: accounts 0024, core 0100 and 0101, docs 0011, and
transactions 0067, 0069, 0070 (forward) and 0071 have their own tests.
"""
import copy
import importlib
import secrets
from functools import lru_cache

import pytest
from django.db import connection, migrations
from django.db.migrations.loader import MigrationLoader

from apps.accounts.models import Ledger
from apps.core.models import Contact, Pending, Report, Setting
from apps.core.models.log import Log
from apps.core.services import access, definition
from apps.orgs.models import OrgBase
from apps.products.models import Item
from apps.sync.services.athena_auth import athena_token
from apps.sync.models import Connection
from apps.transactions.models import Cash, Invoice, Order, TimeEntry

pytestmark = pytest.mark.django_db

#: The data steps this release brings to a database at f0d3fbc0, in the order migrate runs them.
RELEASE = [
    ('accounts', '0027_ledger_rows_take_their_partys_level'),
    ('core', '0103_cleanup_console'),
    ('core', '0104_lists_drop_columns_no_record_carries'),
    ('core', '0105_company_figures_stay_inside'),
    ('core', '0106_employees_view_a_messages_purpose'),
    ('core', '0107_cost_log_access_leaves'),
    ('core', '0108_agent_views_figures_as_staff'),
    ('core', '0109_rep_creates_no_invoice'),
    ('core', '0110_order_cancel_leaf'),
    ('sync', '0014_wchq_token_out_of_the_setting'),
    ('sync', '0017_encrypt_connection_keys'),
]


@pytest.fixture(autouse=True)
def _definitions_read_again():
    yield
    access.clear_cache()
    definition.clear()


@lru_cache(maxsize=None)
def _then(app, name):
    """The models as they were when the migration ran."""
    return MigrationLoader(None).project_state([(app, name)]).apps


def _module(app, name):
    return importlib.import_module(f'apps.{app}.migrations.{name}')


def _migrate(app, name):
    """Run every data step of one migration, in its order."""
    steps = [op for op in _module(app, name).Migration.operations if isinstance(op, migrations.RunPython)]
    assert steps, f'{app}.{name} has no data step'
    for step in steps:
        step.code(_then(app, name), None)


def _store(model, **config):
    """A model's definition as an installed database holds it, whatever a save today would say of it."""
    setting = Setting.objects.get(purpose='wc:model', parent_model=model)
    Setting.objects.filter(pk=setting.pk).update(config=copy.deepcopy(config))
    return setting.pk


def _config(pk):
    return Setting.objects.get(pk=pk).config


def _block(*view, edit=(), **more):
    return {'view': list(view), 'edit': list(edit), 'scope': {}, **more}


# ── core 0105: the one that stopped ──────────────────────────────────────────

def test_0105_dates_its_log_row_when_a_role_list_needs_narrowing():
    pk = _store('order', access={'sets': {'all': ['id', 'lines.cost.unit']}, 'roles': {
        'admin': _block('@all'), 'agent': _block('@all'), 'customer': _block('id', 'lines.cost.unit')}})
    _migrate('core', '0105_company_figures_stay_inside')
    row = Log.objects.get(purpose='audit', action='access_narrowed', record_id=pk)
    assert isinstance(row.dt_created, int) and row.dt_created == row.dt_modified > 1_700_000_000_000     # UTC epoch ms
    assert (row.model_name, row.ida, row.config['changes']) == ('order', str(row.pk), {'customer': ['lines.cost.unit']})
    assert _config(pk)['access']['roles']['customer']['view'] == ['id']


@pytest.mark.parametrize('name', ['0105_company_figures_stay_inside', '0108_agent_views_figures_as_staff'])
def test_a_definition_that_names_no_model_is_passed_by(name):
    """parent_model may be null, and a Log row's model_name may not: 0105 stopped there."""
    pk = _store('order', access={'roles': {'customer': _block('id', 'lines.cost.unit')}})
    Setting.objects.filter(pk=pk).update(parent_model=None)
    before = _config(pk)
    _migrate('core', name)
    assert _config(pk) == before and not Log.objects.filter(action='access_narrowed', record_id=pk).exists()


# ── core 0106 ────────────────────────────────────────────────────────────────

def test_0106_passes_a_role_whose_block_is_a_word():
    pk = _store('ai_message', access={'roles': {'accounting': '*', 'sales': _block('id', 'kind')}})
    for _ in range(2):
        _migrate('core', '0106_employees_view_a_messages_purpose')
        assert _config(pk)['access']['roles'] == {'accounting': '*', 'sales': _block('id', 'kind', 'purpose')}


# ── core 0107 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('model, leaf', [
    ('item', 'cost.log'), ('inventory_layer', 'cost.log'), ('workorder', 'cost.log'),
    ('bill_of_material', 'config.cost_log'), ('serial', 'config.cost_log')])
def test_0107_gives_the_cost_log_to_the_sets_that_keep_cost(model, leaf):
    pk = _store(model, layout={'kept': 1}, access={
        'sets': {'all': ['id', 'zone'], 'all_less_margin': ['id'], 'all_less_cost_margin': ['id'], 'rep_view': ['id']},
        'roles': {'admin': _block('@all'), 'sales': _block('id')}})
    for _ in range(2):
        _migrate('core', '0107_cost_log_access_leaves')
        config = _config(pk)
        assert config['access']['sets'] == {'all': sorted(['id', 'zone', leaf]), 'all_less_margin': sorted(['id', leaf]),
                                            'all_less_cost_margin': ['id'], 'rep_view': ['id']}
        assert config['access']['roles'] == {'admin': _block('@all'), 'sales': _block('id')}
        assert config['layout'] == {'kept': 1}


@pytest.mark.parametrize('name, model, leaf', [('0107_cost_log_access_leaves', 'item', 'cost.log'),
                                               ('0110_order_cancel_leaf', 'order', 'lines.quantity.cancel')])
def test_a_set_the_company_named_is_left_alone_and_said(name, model, leaf, capsys):
    """Q706 (Bill, "yes"): only a set the rule itself named takes the leaf. 0110 grows by 0107's function."""
    own = {'all_less_private': ['id'], 'all_less_cost_private': ['id']}
    pk = _store(model, access={'sets': {'all': ['id'], 'all_less_margin': ['id'], **own},
                               'roles': {'admin': _block('@all'), 'warehouse': _block('@all_less_private')}})
    _migrate('core', name)
    after = _config(pk)
    assert after['access']['sets'] == {'all': sorted(['id', leaf]), 'all_less_margin': sorted(['id', leaf]), **own}
    said = capsys.readouterr().out
    for held in own:
        assert f'  core.{name[:4]} {model}: set {held} left as the company wrote it, without {leaf}\n' in said
    _migrate('core', name)
    assert _config(pk) == after and capsys.readouterr().out == ''


# ── core 0110 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('model, leaf', [('order', 'lines.quantity.cancel'), ('order_line', 'quantity.cancel')])
def test_0110_a_stored_all_set_learns_the_cancelled_quantity(model, leaf):
    pk = _store(model, access={'sets': {'all': ['id'], 'rep_edit': ['id']}, 'roles': {'admin': _block('@all')}})
    for _ in range(2):
        _migrate('core', '0110_order_cancel_leaf')
        assert _config(pk)['access'] == {'sets': {'all': ['id', leaf], 'rep_edit': ['id']}, 'roles': {'admin': _block('@all')}}


def test_0110_gives_the_leaf_to_the_set_a_rep_edits_orders_through_and_to_no_other_that_lacks_cost():
    """Q705 (Bill): "yes reps may complete an order entry". A set for people outside the company gains nothing."""
    outside = 'all_less_cost_margin_commission_process'
    sets = {'all': ['id'], 'all_less_cost_margin': ['id'], outside: ['id'], 'all_less_cost_private': ['id']}
    order = _store('order', access={'sets': sets, 'roles': {'rep': _block('@all_less_cost_margin', edit=['@all_less_cost_margin'])}})
    line = _store('order_line', access={'sets': sets, 'roles': {}})
    leaf = 'lines.quantity.cancel'
    for _ in range(2):
        _migrate('core', '0110_order_cancel_leaf')
        assert _config(order)['access']['sets'] == {**sets, 'all': ['id', leaf], 'all_less_cost_margin': ['id', leaf]}
        assert _config(line)['access']['sets'] == {**sets, 'all': ['id', 'quantity.cancel']}


# ── accounts 0025, products 0030 and 0032 ────────────────────────────────────

def test_0025_removes_the_gl_export_tool_and_no_other_report():
    tool = Report.objects.create(ida='admin-tool-gl-journal-export', name='GL', config={'command': 'gl_journal_export'})
    theirs = Report.objects.create(ida='admin-tool-gl-journal-export', name='Ours', config={'command': 'other'})
    other = Report.objects.create(ida='gl-list', name='List', config={'command': 'gl_journal_export'})
    for _ in range(2):
        _migrate('accounts', '0025_drop_monthly_gl_export_tool')
        assert set(Report.objects.filter(pk__in=[tool.pk, theirs.pk, other.pk]).values_list('pk', flat=True)) == {
            theirs.pk, other.pk}


def test_0030_serial_learns_where_a_unit_is():
    leaves = _module('products', '0030_serial_site_geo_access_leaves').NEW_LEAVES
    portal = _block('ida')
    pk = _store('serial', access={'sets': {'all': ['status', 'ida', leaves[0]], 'portal': ['ida']},
                                  'roles': {'admin': _block('@all'), 'customer': portal}})
    for _ in range(2):
        _migrate('products', '0030_serial_site_geo_access_leaves')
        held = _config(pk)['access']
        assert held['sets'] == {'all': sorted({'status', 'ida', *leaves}), 'portal': ['ida']}
        assert held['roles']['customer'] == portal


def test_0032_the_unbilled_time_items_still_at_0_are_seen():
    rows = {sku: Item.objects.create(ida=sku, sku=sku, name=sku) for sku in ('SVC-PTO', 'SVC-ADMIN', 'BOLT')}
    Item.objects.filter(pk__in=[r.pk for r in rows.values()]).update(security_level=0)
    Item.objects.filter(pk=rows['SVC-ADMIN'].pk).update(security_level=5)
    for _ in range(2):
        _migrate('products', '0032_unbilled_time_items_seen')
        assert {sku: Item.objects.get(pk=r.pk).security_level for sku, r in rows.items()} == {
            'SVC-PTO': 1, 'SVC-ADMIN': 5, 'BOLT': 0}


# ── transactions 0065 to 0077 ────────────────────────────────────────────────

def test_0065_time_items_have_one_purpose_and_the_lists_offer_it():
    made = [Item.objects.create(ida=f'T-{p}', name=p) for p in ('time-billing', 'time-capture', 'resale')]
    for row in made:
        Item.objects.filter(pk=row.pk).update(purpose=row.name)
    pk = _store('item', selectlists={'purpose': [{'value': 'resale', 'label': 'Resale'}, {'value': 'time-billing', 'label': 'B'}],
                                     'kind': ['part']}, select_lists={'purpose': ['time-capture', 'resale']})
    new = _module('transactions', '0065_time_entry_item').NEW
    for _ in range(2):
        _migrate('transactions', '0065_time_entry_item')
        assert [Item.objects.get(pk=r.pk).purpose for r in made] == ['time-tracking', 'time-tracking', 'resale']
        assert _config(pk) == {'selectlists': {'purpose': [{'value': 'resale', 'label': 'Resale'}, new], 'kind': ['part']},
                               'select_lists': {'purpose': ['resale', new]}}


def test_0070_backwards_takes_only_its_own_marks():
    name = '0070_cash_categories_that_are_no_expense'
    before = [{'label': 'Deposit', 'value': 'deposit'}, {'label': 'Travel', 'value': 'Travel', 'expense': True}, 'refund']
    pk = _store('cash', selectlists={'category': before, 'method': ['check']})
    Cash.objects.create(type='cash-in', amount=5, category='deposit')
    _migrate('transactions', name)
    assert _config(pk)['selectlists']['category'] == [
        {**before[0], 'expense': False}, before[1], {'label': 'refund', 'value': 'refund', 'expense': False}]
    for _ in range(2):
        _module('transactions', name).back(_then('transactions', name), None)
        assert _config(pk)['selectlists'] == {'category': [*before[:2], {'label': 'refund', 'value': 'refund'}],
                                              'method': ['check']}


def test_0072_old_entries_get_a_line_each_so_that_the_one_per_cell_rule_can_be_added():
    module = _module('transactions', '0072_time_entry_period_and_destination')
    entry = _store('time_entry', access={'sets': {'all': ['id', 'hours']}, 'roles': {}})
    sheet = _store('time_sheet', access={'sets': {'all': ['id', 'config.lines.hours', 'config.lines.notes']}, 'roles': {}})
    ann = Contact.objects.create(email='ann@time.example')
    rule = next(c for c in TimeEntry._meta.constraints if c.name == 'uniq_time_typed_cell')
    with connection.schema_editor() as editor:                       # the table as it was: no such rule
        editor.remove_constraint(TimeEntry, rule)
    twins = [TimeEntry.objects.create(contact=ann, dt_begin=1_760_000_000_000, line_key='') for _ in range(2)]
    keyed = TimeEntry.objects.create(contact=ann, dt_begin=1_760_000_000_000, line_key='mine')
    for _ in range(2):
        _migrate('transactions', '0072_time_entry_period_and_destination')
        assert [TimeEntry.objects.get(pk=r.pk).line_key for r in (*twins, keyed)] == [
            f'old-{twins[0].pk}', f'old-{twins[1].pk}', 'mine']
        assert _config(entry)['access']['sets']['all'] == sorted(['id', 'hours', *module.GAINED['time_entry']])
        assert _config(sheet)['access']['sets']['all'] == sorted(['id', *module.GAINED['time_sheet']])
    with connection.cursor() as cursor:
        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')              # the rows above are this transaction's own
    with connection.schema_editor() as editor:
        editor.add_constraint(TimeEntry, rule)                       # what the migration does next


def test_0073_every_employee_keeps_time_and_a_sheet_carries_no_approval():
    module = _module('transactions', '0073_time_roles_and_statuses')
    sheet = _store('time_sheet', selectlists={'status': [{'label': 'Open', 'value': 'open'}, {'label': 'Approved', 'value': 'approved'}]},
                   access={'sets': {'all': ['id', 'config.approval.by', 'status']},
                           'roles': {'admin': _block('@all'), 'agent': _block('id', 'config.approval.dt')}})
    entry = _store('time_entry', selectlists={'status': ['open', 'billed']}, access={'roles': {'sales': _block('id')}})
    for _ in range(2):
        _migrate('transactions', '0073_time_roles_and_statuses')
        now = _config(sheet)
        assert now['access']['sets']['all'] == ['id', 'status'] and now['access']['roles']['agent']['view'] == ['id']
        assert now['selectlists']['status'] == [{'label': 'Open', 'value': 'open'}, {'label': 'delete', 'value': 'delete'}]
        assert _config(entry)['selectlists']['status'] == ['open', 'billed', 'delete']
        for config in (now, _config(entry)):
            assert all(config['access']['roles'][role] == module.editor() for role in module.EMPLOYEE_ROLES)


def test_0074_the_clocks_old_leaves_leave_every_list():
    pk = _store('action', access={
        'sets': {'all': ['id', 'config.times', 'config.times.entries.who', 'config.timesheet']},
        'roles': {'admin': _block('@all'), 'sales': _block('id', 'config.times.entries', edit=['config.times', 'status'])}})
    for _ in range(2):
        _migrate('transactions', '0074_action_clock_leaves_go')
        held = _config(pk)['access']
        assert held['sets'] == {'all': ['id', 'config.timesheet']}
        assert held['roles'] == {'admin': _block('@all'), 'sales': _block('id', edit=['status'])}


def test_0075_a_closed_document_is_stamped_with_its_last_change_and_an_open_one_is_not():
    customer = OrgBase.objects.create(company='Initech', org_type='customer')
    order, invoice, dateless, still, stamped = (
        model.objects.create(customer_id=customer.pk) for model in (Order, Invoice, Order, Order, Invoice))

    def was(row, **values):
        type(row).objects.filter(pk=row.pk).update(**{'dt_completed': 0, **values})

    was(order, status='complete', dt_modified=1_760_000_000_000)
    was(invoice, status='paid', dt_modified=0, dt_created=1_750_000_000_000)
    was(dateless, status='canceled', dt_modified=0, dt_created=0)
    was(still, status='open', dt_modified=1_760_000_000_000)
    was(stamped, status='voided', dt_completed=7)
    pk = _store('order', access={'sets': {'all': ['id', 'zone']}, 'roles': {'rep': _block('id')}})
    for _ in range(2):
        _migrate('transactions', '0075_dt_completed')
        assert [type(r).objects.get(pk=r.pk).dt_completed for r in (order, invoice, dateless, still, stamped)] == [
            1_760_000_000_000, 1_750_000_000_000, 1, 0, 7]
        assert _config(pk)['access'] == {'sets': {'all': ['dt_completed', 'id', 'zone']}, 'roles': {'rep': _block('id')}}


def test_0076_and_0077_a_time_entry_learns_applied():
    applied = _module('transactions', '0077_time_entry_status_applied').APPLIED
    pk = _store('time_entry', access={'sets': {'all': ['id', 'hours']}, 'roles': {}},
                selectlists={'status': [{'label': 'Open', 'value': 'open'}, {'label': 'Billed', 'value': 'billed'}]})
    for _ in range(2):
        _migrate('transactions', '0076_time_entry_dt_applied')
        _migrate('transactions', '0077_time_entry_status_applied')
        config = _config(pk)
        assert config['access']['sets']['all'] == ['dt_applied', 'hours', 'id']
        assert config['selectlists']['status'] == [{'label': 'Open', 'value': 'open'}, applied, {'label': 'Billed', 'value': 'billed'}]


# ── the deploy: all of this release's data steps, in order, on one used database ─────────────

def test_the_releases_data_steps_run_in_order_on_a_used_database(capsys):
    leaves = ['id', 'ida', 'lines.cost.unit', 'totals.margin']
    order = _store('order', access={'sets': {'all': leaves}, 'roles': {
        'admin': _block('@all', edit=['@all']), 'agent': _block('@all', edit=['@all']),
        'rep': {'view': ['@all'], 'edit': [], 'create': True}, 'customer': _block('id', 'totals.margin')}},
        layout={'list': {'default': {'columns': [{'field': 'ida'}, {'field': 'company.email'}]}}})
    invoice = _store('invoice', access={'roles': {'rep': _block('id', create=True)}})
    item = _store('item', access={'sets': {'all': ['id', 'cost.last']}, 'roles': {
        'admin': _block('@all'), 'rep': _block('@all')}},
        layout={'list': [{'field': 'ida'}, 'quantity.committed']})
    ledger = _store('ledger', access={'roles': {'agent': _block('id'), 'accounting': _block('id')}})
    message = _store('ai_message', access={'roles': {'sales': _block('id', 'kind')}})
    alice = _store('alice_observation', selectlists={'category': ['anomaly'], 'status': ['active']},
                   layout={'list': {'default': {'columns': [{'field': 'ida'}]}}},
                   access={'roles': {'admin': {'view': '*'}, 'sales': _block('message', 'config')}})
    Report.objects.filter(target_model='alice_observation').delete()
    Setting.objects.filter(ida='alice-data-cleanup').delete()
    owed = Ledger.objects.create(source='AR', value_original=1, value_available=1, org_id=OrgBase.objects.create(
        company='Initech', org_type='customer', security_level=3).pk)
    Ledger.objects.filter(pk=owed.pk).update(security_level=0)
    hq = Connection.objects.create(ida='wchq-conn-upstream', name='WC_HQ', type='wchq-installation')
    Connection.objects.filter(pk=hq.pk).update(ida='wchq-conn-upstream')
    token = secrets.token_hex(16)
    subscribed = Setting.authorized_create(purpose='wc:wchq_connection', name='WCHQ', config={})
    Setting.objects.filter(pk=subscribed.pk).update(config={'subscribed': True, 'athena_token': token})

    for app, name in RELEASE:
        _migrate(app, name)
    said = capsys.readouterr().out
    for line in ('core.0105 order: customer loses 1: totals.margin',
                 f'core.0105 invoice: rep loses 1: {access.CREATE_RIGHT}', f'core.0105 ledger: agent loses 1: {access.WHOLE_BLOCK}',
                 'core.0110 order: lines.quantity.cancel added to the stored sets'):
        assert line in said, said

    held = _config(order)['access']
    assert held['sets'] == {'all': [*leaves[:2], 'lines.cost.unit', 'lines.quantity.cancel', 'totals.margin']}
    assert held['roles']['agent'] == _block('@all', edit=['@all'])
    assert held['roles']['rep'] == {'view': ['@all'], 'edit': [], 'create': True, **access.REP_SCOPES['order']}
    assert _config(order)['layout']['list']['default']['columns'] == [{'field': 'ida'}]
    assert _config(invoice)['access']['roles']['rep']['create'] is False
    assert _config(item)['access']['sets'] == {'all': ['cost.last', 'cost.log', 'id']}
    assert _config(item)['layout'] == {'list': [{'field': 'ida'}]}
    assert set(_config(ledger)['access']['roles']) == {'accounting'}
    assert _config(message)['access']['roles'] == {'sales': _block('id', 'kind', 'purpose')}
    console = _config(alice)
    assert 'cleanup' in console['layout']['list'] and 'config.cleanup.was' in console['access']['sets']['all']
    assert console['access']['roles']['admin'] == {'view': ['@all']}
    assert console['access']['roles']['sales'] == _block('message', 'config.amount')
    assert Report.objects.filter(target_model='alice_observation', name='Proposed corrections').count() == 1
    assert Setting.objects.filter(purpose='wc:feature', ida='alice-data-cleanup').count() == 1
    owed.refresh_from_db(); hq.refresh_from_db(); subscribed.refresh_from_db()
    assert owed.security_level == 3
    assert (athena_token(hq), subscribed.config) == (token, {'subscribed': True})
    kept = Log.objects.filter(purpose='audit', action='access_narrowed', record_id__in=[order, invoice, item, ledger])
    assert kept.count() == 3 and all(isinstance(ms, int) for ms in kept.values_list('dt_created', flat=True))

    # Again: nothing is said, and no row is added or changed.
    def rows():
        return [list(m.objects.order_by('pk').values()) for m in (Setting, Report, Log, Ledger, Connection)]
    after = rows()
    for app, name in RELEASE:
        _migrate(app, name)
    assert capsys.readouterr().out == '' and rows() == after


# ── transactions 0081 ────────────────────────────────────────────────────────

def test_0081_moves_every_place_that_holds_credit_card_to_card():
    """The places core 0092 wrote it. What only mentions it, and every other method, is left."""
    name = '0081_a_card_payment_is_card'
    old, stage = 'credit-card', {'event': 'cash-received', 'postings': [
        {'side': 'debit', 'purpose': 'credit-card', 'account': '1000', 'amount': 5.0},
        {'side': 'credit', 'purpose': 'accounts_receivable', 'account': '1100', 'amount': 5.0}]}
    cash, plain, staged = (Cash.objects.create(type='cash-in', amount=5, method=m, reference_number='zz') for m in (old, 'check', 'check'))
    Cash.objects.filter(pk=cash.pk).update(refs={'keywords': ['credit-card', 'zz'], 'kept': 1},
                                           metadata={'type': old, 'gl_accounts': stage, 'note': 'by credit-card'})
    Cash.objects.filter(pk=staged.pk).update(metadata={'gl_accounts': stage}, refs={'keywords': ['credit-card']})
    Cash.objects.filter(pk=plain.pk).update(metadata={'type': 'check', 'note': old}, refs=None)
    invoice = Invoice.objects.create(totals={})
    Invoice.objects.filter(pk=invoice.pk).update(events=[{'kind': old, 'method': old, 'amount': 5}, {'method': 'write-off'}])
    pending = Pending.objects.create(purpose='zz', model_name='cash', record_id=str(cash.pk), changes={'cash_id': cash.pk})
    Pending.objects.filter(pk=pending.pk).update(changes={'kind': old, 'reason': old})
    report = Report.objects.create(name='zz', target_model='cash')
    Report.objects.filter(pk=report.pk).update(config={
        'fields': {'method': {'options': [old, 'check']}}, 'filter': {'method__in': f'check,{old}', 'reference_number': old},
        'request_filters': {'how': {'field': 'method', 'value': old}, 'category': {'value': old}}})
    search = Report.objects.create(name='zz3', target_model='cash', purpose='search-stored')
    Report.objects.filter(pk=search.pk).update(config={
        'filters': {'method': old, 'method__in': [old, 'check'], 'exclude__method__icontains': old, 'reference_number': old},
        'rules': [{'field': 'method', 'lookup': 'exact', 'value': old}, {'field': 'reference_number', 'value': old}, None, old]})
    odd = Report.objects.create(name='zz4', target_model='cash', purpose='search-stored')
    Report.objects.filter(pk=odd.pk).update(config={'filters': [old], 'rules': {'field': 'method', 'value': old}})
    other = Report.objects.create(name='zz2', target_model='invoice')
    Report.objects.filter(pk=other.pk).update(config={'filter': {'method': old}, 'filters': {'method': old},
                                                      'rules': [{'field': 'method', 'value': old}]})
    definition_pk = _store('cash', defaults={'method': old, 'fields': {'method': old, 'status': 'new'}})
    board = Setting.authorized_create(purpose='wc:zz_board', name='zz board', config={})
    Setting.objects.filter(pk=board.pk).update(config={'cards': {
        'cash': {'filters': {'method': old, 'reference_number': old}, 'exclude': {'method__exact': old}, 'metrics': [
            {'field': 'id'}, {'field': 'amount', 'filters': {'method__in': [old, 'check']},
                              'exclude': {'method__in': ['write-off', old, 'card']}}]},
        'invoice': {'filters': {'method': old}}}})

    def held(row):
        return type(row).objects.filter(pk=row.pk).values().get()
    untouched = held(plain), held(other), held(odd)
    after = None
    for _ in range(2):
        _migrate('transactions', name)
        now = [held(r) for r in (cash, staged, invoice, pending, report, search)] + [_config(definition_pk), _config(board.pk)]
        assert after in (None, now), 'a second run changes nothing'
        after = now
    moved = {**stage, 'postings': [{**stage['postings'][0], 'purpose': 'card'}, stage['postings'][1]]}
    assert after[0]['method'] == 'card' and after[0]['refs'] == {'keywords': ['card', 'zz'], 'kept': 1}
    assert after[0]['metadata'] == {'type': 'card', 'gl_accounts': moved, 'note': 'by credit-card'}
    assert (after[1]['method'], after[1]['metadata'], after[1]['refs']) == (
        'check', {'gl_accounts': moved}, {'keywords': ['credit-card']})
    assert after[2]['events'] == [{'kind': 'card', 'method': 'card', 'amount': 5}, {'method': 'write-off'}]
    assert after[3]['changes'] == {'kind': 'card', 'reason': old}
    assert after[4]['config'] == {
        'fields': {'method': {'options': ['card', 'check']}}, 'filter': {'method__in': 'check,card', 'reference_number': old},
        'request_filters': {'how': {'field': 'method', 'value': 'card'}, 'category': {'value': old}}}
    assert after[5]['config'] == {
        'filters': {'method': 'card', 'method__in': ['card', 'check'], 'exclude__method__icontains': 'card', 'reference_number': old},
        'rules': [{'field': 'method', 'lookup': 'exact', 'value': 'card'}, {'field': 'reference_number', 'value': old}, None, old]}
    assert after[6]['defaults'] == {'method': 'card', 'fields': {'method': 'card', 'status': 'new'}}
    assert after[7]['cards'] == {
        'cash': {'filters': {'method': 'card', 'reference_number': old}, 'exclude': {'method__exact': 'card'}, 'metrics': [
            {'field': 'id'}, {'field': 'amount', 'filters': {'method__in': ['card', 'check']},
                              'exclude': {'method__in': ['write-off', 'card']}}]},
        'invoice': {'filters': {'method': old}}}
    assert (held(plain), held(other), held(odd)) == untouched


@pytest.mark.parametrize('config', [[], {}, {'cards': None}, {'cards': {'cash': {'metrics': [None, {'exclude': None}]}}}])
def test_0081_finds_nothing_where_nothing_holds_it(config):
    """A database with no credit-card anywhere, and settings of any shape."""
    cash = Cash.objects.create(type='cash-in', amount=5, method='check')
    Cash.objects.filter(pk=cash.pk).update(metadata=None, refs=None)
    board = Setting.authorized_create(purpose='wc:zz_board', name='zz board', config={})
    Setting.objects.filter(pk=board.pk).update(config=config)
    Setting.objects.filter(purpose='wc:model', parent_model='cash').update(config=config)
    _migrate('transactions', '0080_cash_lists_what_the_program_writes')
    _migrate('transactions', '0081_a_card_payment_is_card')
    assert _config(board.pk) == config and Cash.objects.get(pk=cash.pk).method == 'check'
    assert Setting.objects.get(purpose='wc:model', parent_model='cash').config == config


# ── transactions 0082 ────────────────────────────────────────────────────────

NO_CARD = '0082_a_cash_keeps_no_card_details'
OLD_TOKEN = secrets.token_hex(8)
OLD_CARD = {'pm_token': OLD_TOKEN, 'last4': '4242', 'brand': 'zz-visa', 'exp_month': 12, 'exp_year': 2031,
            'fingerprint': 'zz-print'}


def _cash_row(**fields):
    cash = Cash.objects.create(amount=5, type='cash-in', method='card')
    Cash.objects.filter(pk=cash.pk).update(**fields)
    return cash.pk


def _row(pk):
    return Cash.objects.filter(pk=pk).values().get()


def _entry(action, **details):
    return {'timestamp': 'zz', 'action': action, 'details': details}


def test_0082_leaves_the_last_four_the_references_and_the_code(capsys):
    old = _cash_row(
        gateway='spreedly', gateway_transaction_id='txn-1', gateway_payment_intent_id='gw-1',
        refs={'card': {**OLD_CARD, 'auth_code': 'ZQ7K2X'}, 'invoice_ids': [7]}, config={'card': OLD_CARD, 'kept': 1},
        gateway_response={'spreedly_token': 'txn-1', 'last4': '4242', 'brand': 'zz-visa', 'status': 'ok'},
        comments={'process': [{'text': f'the card {OLD_TOKEN} was declined'}]},
        metadata={'refunds': [{'event_id': 'ref-1', 'amount_cents': 100, 'reversed': True}],
                  'gateway_metadata': {'fingerprint': 'zz-print', 'note': 'kept'},
                  'userdefined': {'brand': 'our own word', 'pm_token': OLD_TOKEN},
                  'audit_trail': [_entry('gateway_completed', token='txn-1', amount_cents=500),
                                  _entry('gateway_cash_completed', transaction_token='txn-1', gateway='spreedly'),
                                  _entry('gateway_refund', token='ref-1', amount_cents=100),
                                  _entry('gateway_refund', refund_token='ref-0', amount_cents=50),
                                  _entry('gateway_unanswered', message=f'The card {OLD_TOKEN} said so')]})
    before = _row(old)
    _migrate('transactions', NO_CARD)
    said = capsys.readouterr().out
    after = _row(old)
    assert after['refs'] == {'card': {'last4': '4242', 'auth_code': 'ZQ7K2X'}, 'invoice_ids': [7]}
    assert after['config'] == {'card': {'last4': '4242'}, 'kept': 1}
    assert after['gateway_response'] == {'last4': '4242', 'status': 'ok'}
    assert after['comments'] == {'process': [{'text': 'the card [key removed] was declined'}]}
    assert after['metadata'] == {
        'refunds': before['metadata']['refunds'], 'gateway_metadata': {'note': 'kept'},
        'userdefined': {'brand': 'our own word'},
        'audit_trail': [_entry('gateway_completed', amount_cents=500), _entry('gateway_cash_completed', gateway='spreedly'),
                        _entry('gateway_refund', amount_cents=100),
                        _entry('gateway_refund', amount_cents=50, event_id='ref-0'),      # the only place that names it
                        _entry('gateway_unanswered', message='The card [key removed] said so')]}
    changed = {'refs', 'config', 'gateway_response', 'comments', 'metadata'}
    assert {k: v for k, v in after.items() if k not in changed} == {k: v for k, v in before.items() if k not in changed}
    assert '1 of 1 cash rows' in said and 'pm_token 3' in said and OLD_TOKEN not in said

    _migrate('transactions', NO_CARD)
    assert _row(old) == after and '0 of 1 cash rows' in capsys.readouterr().out


@pytest.mark.parametrize('held', [
    {'refs': None, 'metadata': None}, {'refs': [], 'metadata': {'audit_trail': None, 'refunds': 'x'}},
    {'refs': {'card': {'last4': '4242', 'auth_code': 'A1'}}, 'metadata': {'audit_trail': [None, {'details': 'x'}]}},
    {'gateway_response': None, 'metadata': {'refunds': [None, {'event_id': 'r'}], 'type': 'credit-transfer'}}])
def test_0082_finds_nothing_on_a_cash_that_keeps_no_more(held):
    pk = _cash_row(**held)
    before = _row(pk)
    _migrate('transactions', NO_CARD)
    assert _row(pk) == before


def test_0082_says_nothing_where_there_is_no_cash(capsys):
    _migrate('transactions', NO_CARD)
    assert capsys.readouterr().out == ''


# ── transactions 0083 ────────────────────────────────────────────────────────

RULE = '0083_the_token_rule_says_what_is_kept'


def _gateway_setting(**config):
    Setting.objects.filter(purpose='wc:cash_gateway').delete()
    setting = Setting.authorized_create(purpose='wc:cash_gateway', parent_model='setting', ida='cash-gateway', config={})
    Setting.objects.filter(pk=setting.pk).update(config=copy.deepcopy(config))
    return setting.pk


@pytest.mark.parametrize('which', [0, 1])
def test_0083_carries_the_new_text_over_each_one_shipped_before(which, capsys):
    rules = _module('transactions', RULE)
    pk = _gateway_setting(token_rule=rules.SHIPPED_BEFORE[which], currency='CAD')
    for _ in range(2):
        _migrate('transactions', RULE)
        assert _config(pk) == {'token_rule': rules.NEW, 'currency': 'CAD'}
    assert capsys.readouterr().out == ''


@pytest.mark.parametrize('theirs', ['a word', 'a leaf', 'none'])
def test_0083_leaves_what_the_company_wrote(theirs, capsys):
    shipped = _module('transactions', RULE).SHIPPED_BEFORE[0]
    config = {'a word': {'token_rule': {**shipped, 'note': shipped['note'] + ' Ours.'}},
              'a leaf': {'token_rule': {**shipped, 'who': 'zz'}}, 'none': {'currency': 'USD'}}[theirs]
    pk = _gateway_setting(**config)
    _migrate('transactions', RULE)
    assert _config(pk) == config
    assert ('is left' in capsys.readouterr().out) == (theirs != 'none')


# ── sync 0018 ────────────────────────────────────────────────────────────────

LIST = '0018_the_gateway_list_is_on_the_connection'
ACCOUNTS = [{'name': 'our_bank', 'type': 'manual', 'account': 'Our bank', 'gl_account': '1010', 'is_default': True}]


def _spreedly(**fields):
    conn = Connection.objects.create(name='Spreedly', type='api', config={'provider': 'spreedly', 'settings': {'test_mode': False}})
    Connection.objects.filter(pk=conn.pk).update(**fields)
    return conn.pk


def _gateway_settings():
    return Setting.objects.filter(purpose='wc:cash_gateway').count()


def test_0018_moves_what_the_company_entered_to_the_connection_and_deletes_the_setting(capsys):
    rule = {'store': ['last4'], 'never_store': [], 'note': 'ours'}
    _gateway_setting(gateway=[{**ACCOUNTS[0], 'connection_id': None}, {'name': 'zz', 'type': 'spreedly', 'connection_id': 77}],
                     currency='CAD', test_mode=True, token_rule=rule)
    definition_pk = _store('setting', selectlists={'purpose': [
        {'value': 'wc:ui', 'label': 'UI'}, {'value': 'wc:cash_gateway', 'label': 'x'}], 'scope': ['system']}, kept=1)
    pk = _spreedly(status='active', encryption={'credentials': {}})
    before = Connection.objects.filter(pk=pk).values().get()
    _migrate('sync', LIST)
    after = Connection.objects.filter(pk=pk).values().get()
    assert after.pop('config') == {**before.pop('config'), 'gateway': [*ACCOUNTS, {'name': 'zz', 'type': 'spreedly'}],
                                   'currency': 'CAD', 'token_rule': rule}
    assert after == before and _gateway_settings() == 0 and Connection.objects.filter(config__provider='spreedly').count() == 1
    assert _config(definition_pk) == {'selectlists': {'purpose': [{'value': 'wc:ui', 'label': 'UI'}], 'scope': ['system']}, 'kept': 1}
    assert 'named Connection 77' in capsys.readouterr().out
    settled = Connection.objects.filter(pk=pk).values().get()
    _migrate('sync', LIST)
    assert Connection.objects.filter(pk=pk).values().get() == settled and capsys.readouterr().out == ''


def test_0018_makes_the_draft_where_there_is_no_spreedly_connection_and_a_seed_leaves_it():
    from django.core.management import call_command
    from apps.core.management.commands.seed_connections import CONNECTIONS
    Connection.objects.filter(config__provider='spreedly').delete()
    _gateway_setting(gateway=ACCOUNTS, currency='CAD')
    _migrate('sync', LIST)
    _migrate('sync', '0019_card_events_are_off')          # the two together make what the seed makes
    [conn] = Connection.objects.filter(config__provider='spreedly')
    assert (conn.ida, conn.status, conn.owned_by) == ('conn-pay-spreedly', 'draft', '')
    assert conn.uuid and conn.dt_created > 1_700_000_000_000 and _gateway_settings() == 0
    [spec] = [s for s in CONNECTIONS if s['ida'] == conn.ida]
    assert conn.config == {**{k: v for k, v in spec['config'].items() if k != 'token_rule'}, 'gateway': ACCOUNTS, 'currency': 'CAD'}
    assert (conn.name, conn.type, conn.purpose, conn.rules, conn.metadata['class']) == (
        spec['name'], spec['type'], spec['purpose'], spec['rules'], 'cash')
    # Each writes its own comment. The migration's is as it ran ("Workflow > Keys"); the seed's names the control as
    # the screen does today ("Workflow, Keys", e5624331). They say the same thing and are not compared word for word.
    said = [entry['text'] for entry in conn.comments['public']]
    assert said == [_module('sync', LIST).COMMENT, _module('sync', '0019_card_events_are_off').SAID]
    assert 'Workflow > Keys' in said[0] and 'Workflow, Keys' in spec['comment'] and spec['comment'].endswith(said[1])
    # A later seed leaves the draft the migration made as it is: no second Connection, and nothing on it rewritten,
    # its comment and the company's gateway accounts included.
    made = Connection.objects.filter(pk=conn.pk).values().get()
    call_command('seed_connections', only=conn.ida, verbosity=0)
    assert Connection.objects.filter(config__provider='spreedly').count() == 1
    assert Connection.objects.filter(ida=conn.ida).values().get() == made
    assert made['config']['gateway'] == ACCOUNTS


def test_0018_makes_nothing_on_a_new_database(capsys):
    Setting.objects.filter(purpose='wc:cash_gateway').delete()
    before = Connection.objects.count()
    _migrate('sync', LIST)
    assert Connection.objects.count() == before and capsys.readouterr().out == ''


def test_0018_takes_the_one_in_use_of_several():
    _spreedly(status='paused')
    pk = _spreedly(status='active')
    _gateway_setting(gateway=ACCOUNTS)
    _migrate('sync', LIST)
    assert [c.pk for c in Connection.objects.filter(config__gateway=ACCOUNTS)] == [pk]


@pytest.mark.parametrize('case, says', [
    ('several', 'several Spreedly Connections'), ('a leaf', 'does not know: zz_secret'), ('two settings', 'they differ'),
    ('held', 'already holds another currency'), ('another provider', 'is not spreedly')])
def test_0018_stops_where_it_would_guess_or_lose_something(case, says):
    config = {'gateway': ACCOUNTS, 'currency': 'CAD', **({'zz_secret': 'not shown'} if case == 'a leaf' else {})}
    _gateway_setting(**config)
    if case == 'another provider':
        Connection.objects.create(name='zz', type='api', ida='conn-pay-spreedly', config={})
    else:
        _spreedly(**({'config': {'provider': 'spreedly', 'currency': 'USD'}} if case == 'held' else {}))
    if case == 'several':
        _spreedly()
    if case == 'two settings':
        Setting.authorized_create(purpose='wc:cash_gateway', ida='zz', config={'currency': 'USD'})
    before = list(Connection.objects.order_by('pk').values())
    held = _gateway_settings()
    with pytest.raises(RuntimeError, match=says) as stopped:
        _migrate('sync', LIST)
    assert 'not shown' not in str(stopped.value)
    assert list(Connection.objects.order_by('pk').values()) == before and _gateway_settings() == held
