"""Our cost, margin and commission are not readable from outside the company (S2-001; Q562). A rep
views cost and margin (Q741, Bill 2026-12-26, replacing Q571 and Q628 for cost and margin), edits all
three on a quote or order as sales does (Q742, Q743, same day) and none on any other record; the rep's
cases below were rewritten to each. Since a customer's own order line carries the real cost (w2), the shipped lists must not
name it: every shipped role is walked, in every bundle that carries access data."""
import importlib
import json
from pathlib import Path

import pytest

from apps.core.services import access

BACKEND = Path(__file__).resolve().parents[1]
BUNDLES = {'backend/init-bundle.json': BACKEND / 'init-bundle.json',
           'backend/settings-bundle.json': BACKEND / 'settings-bundle.json',
           'backend/demo-bundle.json': BACKEND / 'demo-bundle.json',
           'settings-bundle.json': BACKEND.parent / 'settings-bundle.json'}
INSIDE = set(access.EMPLOYEE_ROLES)
#: Q656 (Bill, 2026-12-25): "yes Alice can set costs, but should alert the user when she must."
#: Written out here, not read from the code: the ruling names these.
OPERATIONS = {'item', 'inventory_layer', 'workorder', 'workorder_line', 'bill_of_material', 'serial', 'pending'}
SOLD = {'quote', 'order'}
SELL = {'quote', 'quote_line', 'order', 'order_line', 'invoice', 'invoice_line'}


def _models(path):
    for setting in json.loads(path.read_text())['settings']:
        acc = (setting.get('config') or {}).get('access')
        if setting.get('purpose') == 'wc:model' and isinstance(acc, dict):
            yield setting['parent_model'], acc


def _reached(acc, role, kind='view'):
    """The leaves a role's list reaches, its sets expanded. A list that is not a list reaches none."""
    paths = (acc.get('roles') or {}).get(role, {}).get(kind)
    return access.expand_sets(paths, acc.get('sets') or {}) if isinstance(paths, list) else []


@pytest.mark.parametrize('name', BUNDLES)
def test_no_shipped_role_outside_the_company_reaches_cost_margin_or_commission(name):
    reached = []
    for key, acc in _models(BUNDLES[name]):
        for role in acc.get('roles') or {}:
            if role in INSIDE or role == 'agent':      # Q670: an agent is inside for these, as staff is
                continue
            for kind in ('view', 'edit'):
                may_not = {'cost', 'margin', 'commission', 'landed'} | ({'process', 'freight'} if role != 'rep' else set())
                if role == 'rep' and kind == 'view':   # Q741: "reps can see cost and margins"
                    continue
                if role == 'rep' and key in SOLD:      # Q742, Q743: as sales does
                    continue
                if key in access.VENDOR_PRICE_MODELS:
                    may_not = may_not - {'cost', 'freight', 'landed'}       # the vendor's own price to us
                reached += [f'{key}/{role}/{kind}: {leaf}' for leaf in _reached(acc, role, kind)
                            if access.figure_kind(leaf, key) in may_not]
    assert not reached, reached[:20]


def test_the_rule_knows_a_figure_by_its_name_wherever_it_sits():
    kind = access.figure_kind
    assert [kind(p) for p in ('cost.unit', 'lines.cost.landed.duty', 'totals.cost', 'events.unit_cost',
                              'finance.cost_tax', 'cost_snapshot')] == ['cost'] * 6
    assert [kind(p) for p in ('totals.margin', 'margin_pct', 'stats.values.avg_margin_pct')] == ['margin'] * 3
    assert [kind(p) for p in ('commission.total', 'lines.commission.reps', 'is_commission',
                              'financial.rep.commissions.ytd')] == ['commission'] * 4
    assert [kind(p) for p in ('price.unit', 'totals.total', 'shipping.costs.customer', 'ida')] == [None] * 4
    # Q562 also names the internal process comments; profit is margin by another name (int1 review 3)
    assert [kind(p) for p in ('comments.process.mgs', 'lines.comments.process.user', 'comments.process',
                              'comments', 'lines.comments')] == ['process'] * 5
    assert [kind(p) for p in ('comments.public.mgs', 'comments.partner.user', 'process', 'config.process')] == [None] * 4
    assert [kind(p) for p in ('profit', 'profit_velocity', 'stats.profit_ytd')] == ['margin'] * 3


@pytest.mark.parametrize('name', BUNDLES)
def test_no_shipped_role_outside_the_company_reads_the_staffs_process_comments_or_profit(name):
    """A customer opened their own invoice and read the staff's internal notes: every command
    writes a line there. A vendor viewed a project's profit (Q562; int1 review 3)."""
    outside = lambda role: role not in INSIDE and role not in ('rep', 'agent')
    reached = [f'{key}/{role}: {leaf}' for key, acc in _models(BUNDLES[name]) for role in acc.get('roles') or {}
               for kind in ('view', 'edit') for leaf in _reached(acc, role, kind)
               if (outside(role) and ('comments.process' in leaf or leaf.split('.')[-1] == 'comments'))
               or ((outside(role) or (role == 'rep' and kind == 'edit' and key not in SOLD)) and 'profit' in leaf)]   # Q670, Q741: margin
    assert not reached, reached[:20]


def test_a_customer_keeps_the_public_comments_and_a_rep_keeps_the_process_ones():
    acc = {'sets': {'customer_view': ['ida', 'comments.public.mgs', 'comments.process.mgs', 'lines.comments.process.mgs']},
           'roles': {'customer': {'view': ['@customer_view'], 'edit': []},
                     'vendor': {'view': ['ida', 'comments.process.user', 'profit'], 'edit': []},
                     'rep': {'view': ['ida', 'comments.process.mgs', 'profit'], 'edit': []},
                     'sales': {'view': ['ida', 'comments.process.mgs', 'profit'], 'edit': []}}}
    narrowed, removed = access.without_company_figures('project', acc)
    assert _reached(narrowed, 'customer') == ['ida', 'comments.public.mgs']
    assert _reached(narrowed, 'vendor') == ['ida']
    assert _reached(narrowed, 'rep') == ['ida', 'comments.process.mgs', 'profit']     # not ruled for a rep: left; Q741
    assert narrowed['roles']['sales'] == acc['roles']['sales']
    assert removed['vendor'] == ['comments.process.user', 'profit'] and 'rep' not in removed


def test_employees_are_left_as_shipped_and_a_rep_edits_a_figure_only_on_a_quote_or_order():
    acc = {'sets': {'all': ['ida', 'cost.unit', 'totals.margin', 'commission.total'],
                    'customer_view': ['ida', 'lines.cost.unit', 'commission.total']},
           'roles': {r: {'view': ['@all'], 'edit': ['@all']} for r in ('admin', 'sales', 'rep', 'agent')}
           | {r: {'view': ['@customer_view', 'totals.margin'], 'edit': []} for r in ('customer', 'buyer', 'guest')}}
    order = access.without_company_figures('order', acc)[0]
    assert order['roles']['rep'] == acc['roles']['rep']                                # Q742, Q743: as sales
    narrowed, removed = access.without_company_figures('customer', acc)
    assert narrowed['sets']['all'] == acc['sets']['all']                              # admin's and sales' own
    assert narrowed['roles']['admin'] == acc['roles']['admin'] and narrowed['roles']['sales'] == acc['roles']['sales']
    assert narrowed['roles']['rep'] == {'view': ['@all'], 'edit': ['@all_less_cost_margin_commission']}
    assert narrowed['roles']['agent'] == acc['roles']['agent']                        # Q670: as staff
    assert _reached(narrowed, 'rep', 'edit') == ['ida']
    for role in ('customer', 'buyer', 'guest'):
        assert _reached(narrowed, role) == ['ida']
    assert removed['customer'] == ['commission.total', 'lines.cost.unit', 'totals.margin']
    assert access.without_company_figures('customer', narrowed) == (narrowed, {})     # once is enough


def test_on_a_buying_document_the_vendor_reads_their_own_price_and_no_margin():
    acc = {'sets': {'vendor_view': ['ida', 'lines.cost.unit', 'lines.totals.margin', 'lines.commission.total']},
           'roles': {'vendor': {'view': ['@vendor_view'], 'edit': []}}}
    assert _reached(access.without_company_figures('purchase', acc)[0], 'vendor') == ['ida', 'lines.cost.unit']
    assert _reached(access.without_company_figures('order', acc)[0], 'vendor') == ['ida']


@pytest.mark.django_db
def test_a_new_installations_defaults_hold_the_same_rule():
    for key in ('order', 'invoice', 'item', 'purchase', 'ledger'):
        acc = access.default_access(key)
        for role in set(acc['roles']) - INSIDE:
            may_not = access.figures_held_from(role, key)
            assert not [leaf for leaf in _reached(acc, role) if access.figure_kind(leaf) in may_not], (key, role)
    assert 'agent' not in access.default_access('ledger')['roles']
    assert 'lines.cost.unit' in _reached(access.default_access('purchase'), 'agent')    # buys for us
    order = access.default_access('order')
    assert _reached(order, 'agent') == _reached(order, 'admin')                         # Q670 (cost was held, Q628)
    assert {'lines.cost.unit', 'totals.margin', 'lines.price.unit'} <= set(_reached(order, 'agent'))


# ── Q670: an agent views cost, margin and price as staff does, on documents too ───────────────
# Bill, 2026-12-25: "Q656 Alice needs price and cost, she is like staff." It widens Q656 (cost in
# operations only, margin held) and overrides Q628 for the agent alone. These two tests replace
# test_the_rule_gives_an_agent_cost_in_operations_and_keeps_margin_from_it and
# test_the_shipped_agent_views_and_edits_cost_in_operations_only, which held that reading.

def test_the_rule_holds_no_figure_from_an_agent_and_a_rep_is_as_ruled():
    assert access.AGENT_COST_MODELS == OPERATIONS                                       # where its cost is logged
    for key in OPERATIONS | SELL | {'customer', 'gl_journal', 'item_xref', 'purchase'}:
        assert access.figures_held_from('agent', key) == frozenset(), key
        assert access.figures_held_from('agent', key) == access.figures_held_from('sales', key), key
    for key in OPERATIONS | SELL:
        assert access.figures_held_from('rep', key) == frozenset(), key                 # Q741
        may_not = set() if key in SOLD else {'cost', 'margin', 'commission', 'landed'}
        assert access.figures_held_from('rep', key, 'edit') == may_not, key                 # Q742, Q743
    assert access.figures_held_from('customer', 'order') == {'cost', 'margin', 'commission', 'process', 'freight', 'landed'}


@pytest.mark.parametrize('name', ['backend/init-bundle.json', 'backend/settings-bundle.json'])
def test_the_shipped_agent_views_what_an_employee_views_on_documents_and_in_operations(name):
    models = dict(_models(BUNDLES[name]))
    for key in (OPERATIONS - {'pending'}) | SELL | {'purchase', 'purchase_line', 'customer'}:
        figures = [leaf for leaf in models[key]['sets']['all'] if access.figure_kind(leaf, key) in ('cost', 'margin')]
        assert figures or key == 'customer', key
        assert _reached(models[key], 'agent') == _reached(models[key], 'sales'), key   # the employee view
        assert set(figures) <= set(_reached(models[key], 'agent')), key
        assert models[key]['roles']['agent']['view'] == ['@all'], key
    for key in SELL:
        assert {leaf for leaf in models[key]['sets']['all'] if leaf.split('.')[-2:-1] == ['price']
                or leaf.startswith(('price.', 'lines.price.'))} <= set(_reached(models[key], 'agent')), key
        if 'rep' in models[key]['roles']:
            assert _reached(models[key], 'rep') == _reached(models[key], 'sales'), key                      # Q741
    assert 'changes' in _reached(models['pending'], 'agent')
    assert {'debit', 'credit'} <= set(_reached(models['gl_journal'], 'agent'))     # Q658, below
    assert 'agent' not in models['ledger']['roles']                                  # not ruled: unchanged


def test_the_rule_points_an_agent_back_at_the_set_it_was_narrowed_from_and_leaves_named_lists():
    """The rule only took away, so a definition written under Q628 points the agent at a narrowed
    copy; as_ruled moves that pointer, and only that."""
    full = ['ida', 'lines.cost.unit', 'totals.margin']
    acc = {'sets': {'all': full, 'all_less_cost_margin': ['ida']},
           'roles': {'admin': {'view': ['@all'], 'edit': ['@all']},
                     'agent': {'view': ['@all_less_cost_margin'], 'edit': ['@all_less_cost_margin'], 'scope': {}},
                     'rep': {'view': ['@all_less_cost_margin'], 'edit': [], 'scope': {'rep_id': 1}}}}
    ruled, removed = access.as_ruled('order', acc)
    assert ruled['roles']['agent'] == {'view': ['@all'], 'edit': ['@all'], 'scope': {}} and removed == {}
    assert ruled['roles']['rep']['view'] == ['@all'] and 'all_less_cost_margin' not in ruled['sets']   # Q741; no one's: removed
    assert access.as_ruled('order', ruled) == (ruled, {})
    acc['roles']['guest'] = {'view': ['@all_less_cost_margin'], 'edit': [], 'scope': {}}
    assert access.as_ruled('order', acc)[0]['sets']['all_less_cost_margin'] == ['ida']       # still the guest's: kept
    named = {'roles': {'agent': {'view': ['ida'], 'edit': [], 'scope': {}}}}
    assert access.as_ruled('order', named) == (named, {})                                    # the company's own list


@pytest.mark.django_db
def test_the_migration_gives_a_stored_agent_the_staff_view_again(capsys):
    from django.apps import apps
    from apps.core.models import Setting
    narrow = importlib.import_module('apps.core.migrations.0105_company_figures_stay_inside')
    widen = importlib.import_module('apps.core.migrations.0108_agent_views_figures_as_staff')
    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    stored = {'sets': {'all': ['id', 'lines.cost.unit', 'totals.margin'], 'all_less_cost_margin': ['id']},
              'roles': {'admin': {'view': ['@all'], 'edit': ['@all'], 'scope': {}},
                        'agent': {'view': ['@all_less_cost_margin'], 'edit': ['@all_less_cost_margin'], 'scope': {}}}}
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': stored})
    widen.forward(apps, None)
    now = Setting.objects.get(pk=setting.pk).config['access']
    assert _reached(now, 'agent') == _reached(now, 'admin') == ['id', 'lines.cost.unit', 'totals.margin']
    assert 'core.0108 order: agent views' in capsys.readouterr().out
    widen.forward(apps, None); narrow.forward(apps, None)                       # again, and the older one: no change
    assert Setting.objects.get(pk=setting.pk).config['access'] == now
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)
    access.clear_cache()


# ── Q658 (Bill, 2026-12-25): an agent reads cost of goods in the journal ("I think users will
# want this"). Held here so the rule, the bundles, a new install and the migration keep it. ──

GL_FIGURES = {'account', 'debit', 'credit', 'source_model', 'source_id'}


@pytest.mark.parametrize('name', ['backend/init-bundle.json', 'backend/settings-bundle.json'])
def test_the_shipped_agent_views_the_journals_amounts_and_edits_none(name):
    journal = dict(_models(BUNDLES[name]))['gl_journal']
    assert GL_FIGURES <= set(_reached(journal, 'agent'))
    assert _reached(journal, 'agent', 'edit') == []                      # reads it; posts nothing
    assert access.as_ruled('gl_journal', journal) == (journal, {})       # what migration 0105 does to it: nothing


@pytest.mark.django_db
def test_an_agent_reads_cost_of_goods_on_a_journal_row(chart_of_accounts):
    """Through the read door, on a new install's defaults: the amount and the account come back."""
    from rest_framework.test import APIClient
    from apps.accounts.models import GlAccount, GlJournal
    from apps.core.models import Contact
    cogs = (GlAccount.objects.filter(name__icontains='cost of goods').first() or GlAccount.objects.first()).ida
    assert access.figures_held_from('agent', 'gl_journal') == frozenset()               # Q670; and no leaf of it is named so
    default = access.default_access('gl_journal')
    assert GL_FIGURES <= set(_reached(default, 'agent')) and _reached(default, 'agent', 'edit') == []
    row = GlJournal.objects.create(ida='SJ-cogs', account=cogs, debit=45.0, type='sales',
                                   source='automation', source_model='invoice', source_id=7, security_level=1)
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='agent@journal.fake', role='agent'))
    reply = client.get(f'/wcapi/gl_journal/{row.pk}/')
    assert reply.status_code == 200, reply.content
    body = reply.json()
    served = body.get('data', body)
    served = served.get('record', served) if isinstance(served, dict) else served
    assert served['debit'] == 45.0 and served['account'] == cogs
    listed = client.get('/wcapi/gl_journal/', {'debit__gte': 40})                       # and may choose rows by it
    assert listed.status_code == 200 and str(row.pk) in str(listed.json())


def test_a_pendings_changes_carry_cost_so_a_vendor_does_not_view_them_and_a_rep_or_an_agent_does():
    """pending.changes is one untyped leaf holding a stock move's unit_cost: the rule reads names,
    so it is named (int1 review 4, as Q656 leaves it)."""
    assert access.figure_kind('changes', 'pending') == 'cost' and access.figure_kind('changes', 'order') is None
    acc = {'sets': {'all': ['id', 'changes', 'reason']},
           'roles': {r: {'view': ['@all'], 'edit': [], 'scope': {}} for r in ('admin', 'agent', 'rep', 'vendor')}}
    ruled, removed = access.as_ruled('pending', acc)
    assert _reached(ruled, 'agent') == _reached(ruled, 'admin') == ['id', 'changes', 'reason']
    assert _reached(ruled, 'rep') == ['id', 'changes', 'reason'] and _reached(ruled, 'vendor') == ['id', 'reason']   # Q741
    assert removed == {'vendor': ['changes']}


@pytest.mark.parametrize('name', BUNDLES)
def test_no_shipped_agent_or_rep_holds_the_ledger(name):
    """The demo and the root bundle gave rep a ledger block with no scope: every customer's
    receivables, once the rows carried their party's level (the w3 re-review, change 1)."""
    ledger = dict(_models(BUNDLES[name]))['ledger']
    assert 'agent' not in ledger['roles'] and 'rep' not in ledger['roles']
    assert {'accounting', 'admin'} & set(ledger['roles'])


def test_a_reps_ledger_block_goes_unless_the_company_wrote_its_scope():
    block = {'view': ['id', 'value_original'], 'edit': []}
    acc = {'roles': {'rep': dict(block), 'agent': dict(block, scope={}), 'accounting': dict(block, scope={})}}
    ruled, removed = access.as_ruled('ledger', acc)
    assert set(ruled['roles']) == {'accounting'}
    assert removed == {'rep': [access.WHOLE_BLOCK], 'agent': [access.WHOLE_BLOCK]}
    scoped = {'roles': {'rep': dict(block, scope={'org_id__in': '$user.customer_ids'})}}
    assert access.as_ruled('ledger', scoped) == (scoped, {})
    assert access.as_ruled('order', acc)[0]['roles'].keys() == acc['roles'].keys()      # the ledger only


@pytest.mark.django_db
@pytest.mark.parametrize('role, reads', [('rep', False), ('agent', False), ('customer', False),
                                         ('accounting', True), ('sales', True)])
def test_a_block_with_no_scope_is_every_row_only_for_an_employee(role, reads):
    """For a portal role a missing scope already meant no rows; for a rep or an agent it meant
    every row. A written {} is still every row."""
    from apps.core.models import Contact, Setting
    from apps.core.services.door import Actor
    from apps.core.services.record_serialize import visible_queryset
    from apps.orgs.models import Customer
    Customer.objects.create(company='Anyone', security_level=1)
    setting = Setting.objects.get(purpose='wc:model', parent_model='customer')
    actor = Actor(user=Contact.objects.create(email=f'{role}@scope.fake', role=role), kind='user', source='test')

    def rows(block):
        acc = json.loads(json.dumps(setting.config['access']))
        acc['roles'][role] = block
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': acc})
        access.clear_cache()
        return visible_queryset('customer', actor=actor)[1].exists()

    try:
        assert rows({'view': ['id', 'company'], 'edit': []}) is reads
        if role != 'customer':                               # a customer's level sees no level-1 stranger
            assert rows({'view': ['id', 'company'], 'edit': [], 'scope': {}}) is True
    finally:
        Setting.objects.filter(pk=setting.pk).update(config=setting.config)
        access.clear_cache()


STORED = {'sets': {'all': ['id', 'ida', 'totals.margin', 'lines.cost.unit', 'commission.total'],
                   'customer_view': ['id', 'ida', 'lines.cost.unit', 'totals.margin', 'commission.total']},
          'roles': {'admin': {'view': ['@all'], 'edit': ['@all'], 'scope': {}},
                    'agent': {'view': ['@all'], 'edit': ['@all'], 'scope': {}},
                    'customer': {'view': ['@customer_view'], 'edit': [], 'scope': {}}}}


def _store(*keys):
    from apps.core.models import Setting
    for key in keys:
        setting = Setting.objects.get(purpose='wc:model', parent_model=key)
        Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': json.loads(json.dumps(STORED))})


@pytest.mark.django_db
def test_the_migration_narrows_a_stored_definition_and_takes_the_agent_off_the_ledger():
    from django.apps import apps
    from apps.core.models import Setting
    migration = importlib.import_module('apps.core.migrations.0105_company_figures_stay_inside')
    _store('order', 'ledger')
    migration.forward(apps, None)
    order = Setting.objects.get(purpose='wc:model', parent_model='order').config
    assert _reached(order['access'], 'customer') == ['id', 'ida']
    assert _reached(order['access'], 'agent') == _reached(order['access'], 'admin')     # Q670: as staff (was narrowed)
    assert _reached(order['access'], 'admin') == STORED['sets']['all']
    ledger = Setting.objects.get(purpose='wc:model', parent_model='ledger').config['access']
    assert 'agent' not in ledger['roles'] and 'admin' in ledger['roles']
    access.clear_cache()


@pytest.mark.django_db
def test_the_migration_says_and_keeps_what_each_role_lost_and_runs_again_safely(capsys):
    """It threw the list of what was removed away: a company that had given a grant on purpose
    found it gone with no line anywhere (int1 review 5)."""
    from django.apps import apps
    from apps.core.models import Setting
    from apps.core.models.log import Log
    migration = importlib.import_module('apps.core.migrations.0105_company_figures_stay_inside')
    _store('order', 'ledger')
    kept = lambda: Log.objects.filter(purpose='audit', action='access_narrowed')
    before = kept().count()
    migration.forward(apps, None)
    said = capsys.readouterr().out
    assert 'order: customer loses 3: commission.total, lines.cost.unit, totals.margin' in said
    assert 'order: agent loses' not in said                                      # Q670: an agent loses no figure
    assert f'ledger: agent loses 1: {access.WHOLE_BLOCK}' in said
    order = Setting.objects.get(purpose='wc:model', parent_model='order')
    row = kept().get(model_name='order', record_id=order.pk)
    assert row.config['changes']['customer'] == ['commission.total', 'lines.cost.unit', 'totals.margin']
    assert row.config['details']['access_before'] == STORED                     # the lists as they stood
    assert kept().count() == before + 2
    # again: nothing changes, nothing is said, nothing more is kept
    settled = order.config['access']
    migration.forward(apps, None)
    assert capsys.readouterr().out == '' and kept().count() == before + 2
    assert Setting.objects.get(pk=order.pk).config['access'] == settled
    # one way, and it says so
    migration.backward(apps, None)
    assert 'one way' in capsys.readouterr().out
    assert Setting.objects.get(pk=order.pk).config['access'] == settled
    assert migration.Migration.operations[0].reverse_code is migration.backward
    access.clear_cache()


# ── one statement of the role rules: migration, bundles and a new install's defaults agree ────

@pytest.mark.parametrize('name', BUNDLES)
def test_every_shipped_bundle_is_as_the_rule_leaves_it(name):
    """access.as_ruled wrote the bundles and is what migration 0105 and default_access call: a
    bundle the rule would still change has drifted from it."""
    drifted = {key: removed or 'sets or blocks differ' for key, acc in _models(BUNDLES[name])
               for ruled, removed in [access.as_ruled(key, acc)] if ruled != acc}
    assert not drifted, dict(list(drifted.items())[:5])


@pytest.mark.parametrize('name', BUNDLES)
def test_a_narrowed_set_lacks_what_its_name_says(name):
    """grown() reads what a narrowed copy of 'all' lacks from its name; a role held from more than
    its set's name says would be handed a new leaf of that kind."""
    wrong = []
    for key, acc in _models(BUNDLES[name]):
        for set_name, members in (acc.get('sets') or {}).items():
            if access.DERIVED_SET not in set_name:
                continue
            lacks = access.set_lacks(set_name)
            wrong += [f'{key}/{set_name}: {m}' for m in members if access.figure_kind(m) in lacks]
            wrong += [f'{key}/{role} on {set_name}' for role, block in acc['roles'].items()
                      if f'@{set_name}' in (block.get('view') or []) and not access.figures_held_from(role, key) <= lacks]
    assert not wrong, wrong[:10]


def test_a_new_freight_leaf_reaches_a_reps_copy_and_no_outsiders():
    """Q741: a rep reads what a carrier charges us. An outsider's copy was named before freight was a kind."""
    outsiders, reps = 'all_less_cost_margin_commission_process', 'all_less_cost_margin'
    leaf = 'shipping.costs.freight'
    grown, added = access.grown('order', {'sets': {'all': ['id'], outsiders: ['id'], reps: ['id']}, 'roles': {}})
    assert leaf in added and leaf in grown['sets'][reps] and leaf not in grown['sets'][outsiders]


@pytest.mark.django_db
def test_a_new_installs_defaults_and_the_migration_come_from_the_same_rule():
    from apps.core.constants.model_registry import MODEL_REGISTRY
    checked = 0
    for meta in MODEL_REGISTRY.values():
        try:
            acc = access.default_access(meta.key)
        except Exception:  # noqa: BLE001 - a registry entry with no Django model has no leaves
            continue
        assert access.as_ruled(meta.key, acc) == (acc, {}), meta.key
        checked += 1
    assert checked > 60
    source = (BACKEND / 'apps/core/migrations/0105_company_figures_stay_inside.py').read_text()
    assert 'as_ruled(setting.parent_model, held)' in source and 'figure_kind' not in source


@pytest.mark.django_db
def test_the_item_list_a_customer_is_served_has_no_cost_column_and_an_employees_an_agents_and_a_reps_keep_it():
    """One list per model ships, with cost.last on it. The list a role is served is cut to its view
    list, so a customer is offered no column that a filter would then refuse (S2-003)."""
    from apps.core.models import Contact, Setting
    from apps.core.services.door import Actor
    from apps.core.services.field_projection import filter_setting_layout
    shipped = next(s for s in json.loads(BUNDLES['backend/init-bundle.json'].read_text())['settings']
                   if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'item')
    setting = Setting.objects.get(purpose='wc:model', parent_model='item')
    setting.config = shipped['config']
    setting.save()
    access.clear_cache()

    def columns(role):
        actor = Actor(user=Contact.objects.create(email=f'{role}@list.example', role=role, is_staff=True),
                      kind='user', source='wcapi')
        served = filter_setting_layout(actor, {'purpose': 'wc:model', 'parent_model': 'item',
                                               'config': json.loads(json.dumps(shipped['config']))})
        return [name for name in _names(served['config']['layout'].get('list')) if access.figure_kind(name)]

    assert 'cost.last' in columns('admin')
    assert columns('customer') == []
    assert 'cost.last' in columns('agent') and 'cost.last' in columns('rep')            # Q670, Q741
    access.clear_cache()


def _names(node):
    if isinstance(node, dict):
        return ([node['field']] if isinstance(node.get('field'), str) else []) + [
            n for v in node.values() for n in _names(v)]
    if isinstance(node, list):
        return [n for v in node for n in (_names(v) if isinstance(v, (dict, list)) else [v] if isinstance(v, str) else [])]
    return []


@pytest.mark.parametrize('name', ['backend/init-bundle.json', 'backend/settings-bundle.json'])
def test_employees_view_the_purpose_the_shipped_message_list_shows(name):
    roles = dict(_models(BUNDLES[name]))['ai_message']['roles']
    for role in access.MESSAGE_STAFF_ROLES:
        assert 'purpose' in roles[role]['view'], role
    assert 'purpose' in access.STAFF_MESSAGE_ACCESS['view']


@pytest.mark.django_db
def test_the_migration_adds_purpose_to_a_stored_employee_list():
    from django.apps import apps
    from apps.core.models import Setting
    migration = importlib.import_module('apps.core.migrations.0106_employees_view_a_messages_purpose')
    setting = Setting.objects.get(purpose='wc:model', parent_model='ai_message')
    config = json.loads(json.dumps(setting.config))
    config['access']['roles']['sales'] = {'view': ['id', 'kind'], 'edit': [], 'scope': {}}
    config['access']['roles']['admin'] = {'view': ['@all'], 'edit': ['@all'], 'scope': {}}
    Setting.objects.filter(pk=setting.pk).update(config=config)
    migration.forward(apps, None)
    roles = Setting.objects.get(pk=setting.pk).config['access']['roles']
    assert roles['sales']['view'] == ['id', 'kind', 'purpose'] and roles['admin']['view'] == ['@all']
    access.clear_cache()


# ── a rep's rows: the shipped scopes, one statement (the w10 review, b) ────────────────────────
# A block with no scope is no rows for anyone but an employee, so the demo bundle's rep, whose
# blocks named none, saw no customer, order, quote or invoice.

@pytest.mark.parametrize('name', BUNDLES)
def test_every_shipped_rep_block_on_a_model_a_rep_works_has_the_shipped_scope(name):
    blocks = {key: acc['roles']['rep'] for key, acc in _models(BUNDLES[name])
              if key in access.REP_SCOPES and isinstance((acc.get('roles') or {}).get('rep'), dict)}
    assert {'customer', 'contact', 'order', 'invoice'} <= set(blocks), sorted(blocks)
    wrong = {key: block.get('scope', 'no scope') for key, block in blocks.items()
             if block.get('scope', 'no scope') != access.REP_SCOPES[key]['scope']}
    assert not wrong, wrong


def test_the_rep_scopes_init_bundle_ships_are_the_rules_own():
    shipped = {key: {k: acc['roles']['rep'].get(k) for k in ('scope', 'edit_scope')}
               for key, acc in _models(BUNDLES['backend/init-bundle.json'])
               if isinstance((acc.get('roles') or {}).get('rep'), dict)}
    assert shipped == access.REP_SCOPES


def test_the_rule_gives_a_rep_block_with_no_scope_the_shipped_one_and_keeps_a_written_one():
    block = {'view': ['id', 'ida'], 'edit': ['ida']}
    ruled, removed = access.as_ruled('order', {'roles': {'rep': dict(block), 'sales': dict(block)}})
    assert ruled['roles']['rep'] == {**block, **access.REP_SCOPES['order']} and removed == {}
    assert ruled['roles']['sales'] == block                                     # an employee's is left as it is
    assert access.as_ruled('order', ruled) == (ruled, {})                       # running it again changes nothing
    written = {'roles': {'rep': dict(block, scope={'rep_id': 7})}}
    assert access.as_ruled('order', written) == (written, {})                   # the company's own decision stays
    assert 'scope' not in access.as_ruled('shipment', {'roles': {'rep': dict(block)}})[0]['roles']['rep']


# ── Re-review 8: a set the company named itself is the company's ──────────────────────────────
# Any set with '_less_' in its name was taken for one the rule made: an agent on a company's own
# 'all_less_private' was moved to '@all', and the set deleted when no other role used it. A
# migration runs once, so this could not be repaired after release.

OWN = {'sets': {'all': ['id', 'lines.cost.unit', 'notes.private'], 'all_less_private': ['id', 'lines.cost.unit'],
                'all_less_cost_margin': ['id', 'notes.private']},
       'roles': {'admin': {'view': ['@all'], 'edit': ['@all'], 'scope': {}},
                 'agent': {'view': ['@all_less_private'], 'edit': ['@all_less_cost_margin'], 'scope': {}}}}


def test_only_a_name_the_rule_writes_is_taken_for_the_rules_own_set():
    assert access.rules_own_set('all_less_cost_margin') == 'all'
    assert access.rules_own_set('rep_view_less_cost_margin_commission_process') == 'rep_view'
    for name in ('all_less_private', 'all', 'careless_people', 'all_less_', 'all_less_cost_private'):
        assert access.rules_own_set(name) is None, name


def test_an_agent_on_a_set_its_company_named_is_left_there_and_the_set_is_kept():
    ruled, removed = access.as_ruled('order', json.loads(json.dumps(OWN)))
    assert ruled['roles']['agent']['view'] == ['@all_less_private']                 # the company's: left
    assert ruled['sets']['all_less_private'] == ['id', 'lines.cost.unit']          # and kept
    assert ruled['roles']['agent']['edit'] == ['@all']                             # the rule's own pointer: widened (Q670)
    assert 'all_less_cost_margin' not in ruled['sets'] and removed == {}
    assert access.agent_lists_left('order', OWN) == [('view', ['@all_less_private'])]
    assert access.as_ruled('order', ruled) == (ruled, {})


@pytest.mark.django_db
@pytest.mark.parametrize('number', ['0105_company_figures_stay_inside', '0108_agent_views_figures_as_staff'])
def test_each_migration_prints_the_agent_list_it_widened_and_the_one_it_left_alone(number, capsys):
    from django.apps import apps
    from apps.core.models import Setting
    migration = importlib.import_module(f'apps.core.migrations.{number}')
    setting = Setting.objects.get(purpose='wc:model', parent_model='order')
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': json.loads(json.dumps(OWN))})
    migration.forward(apps, None)
    said = capsys.readouterr().out
    tag = f'core.{number[:4]} order: agent'
    assert f"{tag} views ['@all_less_private'], edits ['@all'] (was ['@all_less_private'], ['@all_less_cost_margin'])" in said
    assert f'{tag} view list left as the company wrote it (1 entries: @all_less_private)' in said
    now = Setting.objects.get(pk=setting.pk).config['access']
    assert now['roles']['agent']['view'] == ['@all_less_private'] and 'all_less_private' in now['sets']
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)
    access.clear_cache()


# ── Q669 (Bill, 2026-12-25: "rep no"): a rep creates no invoice ───────────────────────────────
# w11's door asks the create right of every command that makes an invoice; the shipped invoice
# definition gave a rep that right.

def _rep(acc):
    return (acc.get('roles') or {}).get('rep') or {}


@pytest.mark.parametrize('name', ['backend/init-bundle.json', 'backend/settings-bundle.json'])
def test_no_shipped_rep_may_create_an_invoice_and_a_rep_still_creates_quotes_and_orders(name):
    models = dict(_models(BUNDLES[name]))
    assert _rep(models['invoice'])['create'] is False
    assert _rep(models['quote'])['create'] is True and _rep(models['order'])['create'] is True
    assert models['invoice']['roles']['sales']['create'] is True                # an employee: as shipped


@pytest.mark.parametrize('name', BUNDLES)
def test_no_shipped_bundle_gives_a_rep_the_right_to_create_an_invoice(name):
    assert not [key for key, acc in _models(BUNDLES[name]) if key == 'invoice' and _rep(acc).get('create')]


@pytest.mark.django_db
def test_the_rule_the_seed_and_the_migration_take_a_reps_right_to_create_an_invoice(capsys):
    from django.apps import apps
    from apps.core.models import Setting
    block = {'view': ['id'], 'edit': ['id'], 'scope': {'rep_id': 1}, 'create': True, 'delete': False}
    acc = {'roles': {'rep': dict(block), 'sales': dict(block, scope={})}}
    ruled, removed = access.as_ruled('invoice', acc)
    assert ruled['roles']['rep']['create'] is False and ruled['roles']['sales']['create'] is True
    assert ruled['roles']['rep']['edit'] == [] and ruled['roles']['sales']['edit'] == ['id']                # Q624
    assert removed == {'rep': [access.CREATE_RIGHT, 'id']}
    assert access.as_ruled('invoice', ruled) == (ruled, {})
    assert access.as_ruled('order', acc)[0]['roles']['rep']['create'] is True             # an order: still theirs
    assert not _rep(access.default_access('invoice')).get('create')                       # a new install
    migration = importlib.import_module('apps.core.migrations.0109_rep_creates_no_invoice')
    setting = Setting.objects.get(purpose='wc:model', parent_model='invoice')
    Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'access': acc})
    migration.forward(apps, None)
    assert Setting.objects.get(pk=setting.pk).config['access']['roles']['rep']['create'] is False
    assert f'core.0109 invoice: rep loses 2: {access.CREATE_RIGHT}, id' in capsys.readouterr().out
    Setting.objects.filter(pk=setting.pk).update(config=setting.config)
    access.clear_cache()
