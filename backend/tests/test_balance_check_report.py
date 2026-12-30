"""The Balance Check report (Bill, Q868): the balance check a person runs from the app.

One implementation: the report, ``manage.py check_balances`` and Alice all call ``balance_checker.check_balances``.
The report is a Report record (RPT-BALANCE-CHECK, on the GL Journal list) drawn by the server through
GET /wcapi/report/run/, for accounting, an admin and a superuser. It only reads.
"""
import io
import json
import re
from pathlib import Path

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.services import balance_checker, balance_report
from tests.shipped_reports import report as shipped_report, shipped

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

KEPT = ('uuid', 'ida', 'name', 'description', 'target_model', 'output_type', 'category', 'role_required',
        'sort_order', 'explanation', 'config')


@pytest.fixture
def the_report():
    """The report as init-bundle.json ships it."""
    from apps.core.models import Report
    row = shipped_report('RPT-BALANCE-CHECK')
    return Report.objects.create(**{k: row[k] for k in KEPT}, is_active=True)


def _client(role, **more):
    from apps.core.models import Contact
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **more)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _run(client, **more):
    return client.get('/wcapi/report/run/', {'report': 'Balance Check', 'model': 'gl_journal', **more})


def _page(role='accounting'):
    """The page as the door draws it for this role (HTML: the PDF is the same page laid out)."""
    from apps.core.models import Contact
    from apps.core.services.door import Actor
    from apps.core.services.render_report import render_report
    user = Contact.objects.create(email=f'{role}-page-{Contact.objects.count()}@example.com', role=role)
    return render_report('Balance Check', 'gl_journal', fmt='html', actor=Actor(kind='user', user=user))


def _command():
    """What ``manage.py check_balances --json`` prints, and whether it left with status 1."""
    out = io.StringIO()
    try:
        call_command('check_balances', '--json', stdout=out)
        left = 0
    except SystemExit as e:
        left = e.code
    return json.loads(out.getvalue()), left


def _same(a, b):
    """Two runs of the check agree on everything but the second they ran."""
    return {**a, 'dt_checked': None} == {**json.loads(json.dumps(b, default=str)), 'dt_checked': None}


# ── the words are kept with the checks ──

def test_every_kind_the_checks_write_has_its_words_and_no_others():
    source = Path(balance_checker.__file__).read_text().split('EXPLAINED = {')[0] \
        + Path(balance_checker.__file__).read_text().split('def check_ended_documents')[1].split('def _event_scope')[0]
    written = set(re.findall(r"(?<!field=)'((?:inventory|pending|cash|gl|document|package|ledger|org)\.[a-z_]+|line_cost_zero)'", source))
    written -= {'ledger.value_available', 'ledger.org_id'}                    # fields, named in field=
    written |= {f'{label}.{key}' for label, key in (('invoice', 'received'), ('invoice', 'adjusted'), ('invoice', 'balance'),
                                                     ('receipt', 'paid'), ('receipt', 'balance'))}
    written |= {'cash.customer', 'cash.vendor', balance_checker.COULD_NOT_RUN, balance_checker.COULD_NOT_READ}
    assert written == set(balance_checker.EXPLAINED)
    assert balance_checker.ADVISORY <= set(balance_checker.EXPLAINED)
    for kind, (area, name, coaching) in balance_checker.EXPLAINED.items():
        assert area in balance_checker.AREAS or kind in (balance_checker.COULD_NOT_RUN, balance_checker.COULD_NOT_READ)
        assert name and coaching.endswith('.') and len(coaching) < 330, kind
    assert 'unjournalize that document and journalize it once more' in balance_checker.EXPLAINED['gl.inventory_vs_layers'][2]


def test_the_readme_names_every_check_as_the_report_does():
    readme = (Path(balance_checker.__file__).parents[1] / 'readmes' / 'balance_check.md').read_text()
    readme = ' '.join(readme.split())
    missing = [name for kind, (_, name, _) in balance_checker.EXPLAINED.items()
               if kind != balance_checker.COULD_NOT_RUN and f'**{name}.**' not in readme]
    assert missing == []
    for kind in balance_checker.ADVISORY:                   # and says which are advice
        assert re.search(re.escape(f'**{balance_checker.EXPLAINED[kind][1]}.**') + r' Advice', readme), kind


def test_both_packages_ship_the_report_the_same():
    row = shipped_report('RPT-BALANCE-CHECK')
    demo, = [r for r in shipped('demo-bundle.json') if r['ida'] == 'RPT-BALANCE-CHECK']
    assert {k: row[k] for k in KEPT} == {k: demo[k] for k in KEPT}
    assert (row['name'], row['target_model'], row['output_type'], row['role_required'], row['config']) == (
        'Balance Check', 'gl_journal', 'print', 'accounting', {'template': balance_report.TEMPLATE})
    assert not row['config'].get('form')                    # so the Reports dialog asks the server to draw it


# ── a clean run ──

def test_a_clean_database_says_so_with_the_time_it_ran(the_report):
    from apps.core.models import Setting
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**(company.config or {}), 'regional': {'timezone': 'America/Chicago'}})
    result = balance_checker.check_balances()
    assert result['balanced'] and not result['findings'], result['findings']
    assert set(result['checked']) == set(balance_checker.AREAS)              # every area ran
    out = _page()
    html = out['html']
    kinds = len(balance_checker.EXPLAINED) - 1
    assert f'The books balance. All {kinds} checks ran and none found a difference.' in html
    assert html.count('class="state-clean">clean<') == kinds and 'differ' not in html.split('<h2>Every check</h2>')[1].split('<h2>')[0]
    assert 'None: no void, canceled or deleted document still counts.' in html
    ran = re.search(r'Run (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (C[SD]T) \((\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC\)', html)
    assert ran, html[:1500]
    from datetime import datetime
    apart = datetime.fromisoformat(ran[3]) - datetime.fromisoformat(ran[1])
    assert apart.total_seconds() in (5 * 3600, 6 * 3600)                     # stored UTC, shown in the company's time
    assert out['used']['count'] == 0 and out['used']['report'].pk == the_report.pk


def test_the_time_is_utc_when_the_company_names_no_zone():
    assert balance_report._times('2026-12-29T18:00:00Z') == (
        '2026-12-29 18:00:00 UTC (the company profile names no time zone, regional.timezone, to show it in)')


def test_through_the_door_it_is_a_pdf_and_the_run_is_recorded(the_report):
    from apps.core.models.log import Log
    answer = _run(_client('accounting'))
    assert answer.status_code == 200 and answer['Content-Type'] == 'application/pdf' and answer.content[:4] == b'%PDF'
    entry = Log.objects.filter(purpose='report-use', record_id=the_report.pk).latest('pk')
    assert entry.action == 'printed'
    the_report.refresh_from_db()
    assert the_report.metadata['used'][0]['count'] == 0 and the_report.metadata['flow']['last_used_utc'].endswith('+00:00')


# ── who ──

@pytest.mark.parametrize('role', ['accounting', 'admin'])
def test_accounting_and_an_admin_run_it(the_report, role):
    assert _run(_client(role)).status_code == 200


def test_a_superuser_runs_it(the_report):
    assert _run(_client('sales', is_superuser=True)).status_code == 200


@pytest.mark.parametrize('role', ['sales', 'production', 'warehouse', 'support', 'agent', 'rep'])
def test_another_staff_role_is_refused(the_report, role):
    from apps.accounts.models import GlJournal
    row = GlJournal.objects.create(account='1200-inventory', debit=0, credit=0, ida='ZZ-ROLE')
    for more in ({}, {'id': row.pk}):                       # a row selected in the list changes nothing
        answer = _run(_client(role), **more)
        assert answer.status_code == 403 and answer.json()['error']['code'] == 'role_required', answer.content
        assert 'accounting or an admin' in answer.json()['message'] and role in answer.json()['message']


@pytest.mark.parametrize('role', ['customer', 'vendor'])
def test_a_portal_role_is_refused(the_report, role):
    answer = _run(_client(role))
    assert answer.status_code == 403 and answer.json()['error']['code'] == 'staff_required'


def test_the_code_refuses_too_whatever_door_called_it():
    from apps.core.services.door import Refused
    from types import SimpleNamespace
    for role in ('sales', None):
        with pytest.raises(Refused) as refused:
            balance_report.read(SimpleNamespace(role=role))
        assert (refused.value.status, refused.value.code) == (403, 'role_required')


# ── planted differences ──

def _plant():
    """One difference or more in each area, written straight to the tables as no door would."""
    from apps.accounts.models import GlAccount, GlJournal, Ledger
    from apps.core.models import Pending
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.transactions.models import Cash, Invoice, Order, OrderLine, Package
    planted = {}
    # stock: 100 on hand that no recorded change and no layer explains; available does not follow
    planted['item'] = Item.objects.create(ida='ZZ-STOCK', name='zz planted')
    Item.objects.filter(pk=planted['item'].pk).update(quantity={'on_hand': 100, 'allocated': 0, 'available': 90})
    # recorded changes: one that never applied
    stuck = Pending.objects.create(model_name='item', record_id=str(planted['item'].pk), purpose='inventory-qty-change',
                                   dt_processed=1, changes={'on_so': 1})
    Pending.objects.filter(pk=stuck.pk).update(dt_processed=0, dt_created=1)
    planted['stuck'] = stuck
    # money: a payment showing 40.00 available with nothing applied to its 100.00
    planted['customer'] = Customer.objects.create(company='zz Planted Customer', ida='ZZ-CUST')
    cash = Cash.objects.create(ida='ZZ-CASH', customer_id=planted['customer'].pk, amount=100, available=100)
    Cash.objects.filter(pk=cash.pk).update(available=40)
    planted['cash'] = cash
    # the ledger: a row for a payment that is gone
    planted['row'] = Ledger.objects.create(model_name='cash', parent_id=900_001, source='AR', ida='ZZ-L',
                                           org_id=planted['customer'].pk, value_available=25)
    # the GL: 50.00 on the inventory account that no posted stock explains
    assert GlAccount.objects.filter(ida='1200-inventory', used_for='inventory').exists()
    GlJournal.objects.create(account='1200-inventory', debit=50, source='automation', source_model='zz', source_id=1, ida='ZZ-GL')
    # a document that ended and still counts: a void invoice, not journalized, with 30.00 as its balance
    void = Invoice.objects.create(ida='ZZ-VOID', customer_id=planted['customer'].pk, totals={'total': 30, 'balance': 30})
    Invoice.objects.filter(pk=void.pk).update(status='void')
    planted['void'] = void
    # costs: an open order line at 0 on an item that costs 4.00
    costed = Item.objects.create(ida='ZZ-COST', name='zz costed', cost={'standard': 4, 'last': 4})
    order = Order.objects.create(ida='ZZ-ORDER', status='released', customer_id=planted['customer'].pk)
    OrderLine.objects.create(order=order, line_number=10, item_fk=costed, item={'item_id': costed.pk, 'ida_item': costed.ida},
                             quantity={'active': 2}, cost={'unit': 0})
    planted['order'] = order
    # packages: one of an order that is not there
    planted['package'] = Package.objects.create(order_id=900_002, status='closed')
    return planted


def test_each_planted_difference_is_listed_with_its_figures_its_words_and_its_links(the_report, settings):
    planted = _plant()
    result = balance_checker.check_balances()
    found = {}
    for f in result['findings']:
        found.setdefault(f['check'], []).append(f)
    assert not result['balanced']
    wanted = {'inventory.pending_journal', 'inventory.layers', 'inventory.available', 'pending.stuck', 'cash.available',
              'ledger.no_record', 'gl.inventory_vs_layers', 'document.ended_but_counted', 'line_cost_zero', 'package.order_missing'}
    assert wanted <= set(found), sorted(found)
    assert {balance_checker.EXPLAINED[k][0] for k in wanted} == set(balance_checker.AREAS)       # every area has one

    out = _page()
    html = out['html']
    base = settings.PORTAL_URL.rstrip('/')
    assert out['used']['count'] == len(result['findings'])
    kinds = sum(1 for k in found if k not in balance_checker.ADVISORY)
    differences = sum(len(v) for k, v in found.items() if k not in balance_checker.ADVISORY)
    assert f'Not balanced: {differences} difference(s) in {kinds} of {len(balance_checker.EXPLAINED) - 1} checks.' in html
    assert 'The books balance' not in html
    for kind in found:                                      # each kind found: its name twice (the list, its section) and its coaching
        _, name, coaching = balance_checker.EXPLAINED[kind]
        assert html.count(_text(name)) == 2 and _text(coaching) in html, kind

    def row(kind, record_id, field=None):
        finding, = [f for f in found[kind] if f['record_id'] == record_id and (field is None or f.get('field') == field)]
        return finding

    def shown(finding, link):
        """The finding's row: its link, then the two figures and the difference in the checker's own numbers."""
        figures = ''.join(f'<td class="text-right">{balance_report._figure(finding[k])}</td>' for k in ('have', 'expect', 'gap'))
        assert re.search(re.escape(link) + r'.*?</td>' + re.escape(figures), html, re.S), (link, figures)
        assert _text(finding['message']) in html

    item, cash, customer = planted['item'], planted['cash'], planted['customer']
    on_hand = row('inventory.pending_journal', item.pk, 'on_hand')
    assert (on_hand['have'], on_hand['expect'], on_hand['gap']) == (100, 0, 100)
    shown(on_hand, f'<a href="{base}/item/{item.pk}">item ZZ-STOCK</a>')
    assert '<td class="text-right">100.00</td><td class="text-right">0.00</td><td class="text-right">100.00</td>' in html
    available = row('inventory.available', item.pk)
    assert (available['have'], available['expect'], available['gap']) == (90, 100, -10)
    shown(available, f'<a href="{base}/item/{item.pk}">item ZZ-STOCK</a>')
    paid = row('cash.available', cash.pk)
    assert (paid['have'], paid['expect'], paid['gap']) == (40, 100, -60)
    shown(paid, f'<a href="{base}/cash/{cash.pk}">cash ZZ-CASH</a>')
    gone = row('ledger.no_record', planted['row'].pk)
    assert (gone['have'], gone['expect']) == (25, 0)
    shown(gone, f'<a href="{base}/ledger/{planted["row"].pk}">ledger ZZ-L</a>')
    account = [f for f in found['ledger.account'] if f['record_id'] == customer.pk][0]    # one for its invoices, one for its payments
    shown(account, f'<a href="{base}/customer/{customer.pk}">customer ZZ-CUST zz Planted Customer</a>')
    gl, = found['gl.inventory_vs_layers']
    assert (gl['have'], gl['expect'], gl['gap']) == (50, 0, 50)
    shown(gl, 'gl journal')
    stuck = row('pending.stuck', planted['stuck'].pk)
    assert f'<a href="{base}/pending/{stuck["record_id"]}">' in html and stuck['also'] == [{'model': 'item', 'record_id': str(item.pk)}]
    cost, = found['line_cost_zero']
    assert (cost['have'], cost['expect']) == (0, 4) and {'model': 'order', 'record_id': planted['order'].pk} in cost['also']
    assert f'<a href="{base}/order/{planted["order"].pk}">order ZZ-ORDER</a>' in html
    assert f'<a href="{base}/package/{planted["package"].pk}">' in html and 'also' not in row('package.order_missing', planted['package'].pk)

    ended = html.split('<h2>Ended documents that still count</h2>')[1]
    void = row('document.ended_but_counted', planted['void'].pk)
    assert void['have'] == 30 and f'<a href="{base}/invoice/{planted["void"].pk}">invoice ZZ-VOID</a>' in ended
    assert '<td class="text-right">30.00</td><td class="text-right">0.00</td><td class="text-right">30.00</td>' in ended
    assert 'set its status to planned and save' in ended \
        and balance_checker.EXPLAINED['document.ended_but_counted'][1] not in html.split('<h2>Differences</h2>')[1].split('<h2>')[0]


def test_the_command_and_the_report_give_the_same_answer_from_the_same_code(the_report, monkeypatch):
    from apps.core.management.commands import check_balances as command
    from types import SimpleNamespace
    assert command.check_balances is balance_checker.check_balances
    clean, left = _command()
    assert left == 0 and _same(clean, balance_report.read(SimpleNamespace(role='accounting')))
    _plant()
    printed, left = _command()
    assert left == 1 and printed['findings'] and _same(printed, balance_report.read(SimpleNamespace(role='admin')))
    # the report asks for the whole check and nothing narrower
    asked = []
    monkeypatch.setattr(balance_checker, 'check_balances', lambda *a, **k: asked.append((a, k)) or printed)
    balance_report.read(SimpleNamespace(role='accounting'))
    assert asked == [((), {})]


def test_it_writes_nothing(the_report):
    from django.apps import apps
    from django.db import router
    from types import SimpleNamespace
    _plant()
    models = [m for m in apps.get_models() if m._meta.managed and not m._meta.proxy and router.db_for_read(m) == 'default']
    before = {m._meta.label: list(m._base_manager.order_by('pk').values()) for m in models}
    assert 'Not balanced' in balance_report.page(balance_report.read(SimpleNamespace(role='accounting')), {})
    assert {m._meta.label: list(m._base_manager.order_by('pk').values()) for m in models} == before


# ── a check that cannot run ──

def test_a_check_that_cannot_run_says_so_and_is_never_clean(the_report, monkeypatch):
    def broken():
        raise RuntimeError('zz the table is missing')
    monkeypatch.setattr(balance_checker, 'check_gl_inventory', broken)
    result = balance_checker.check_balances()
    stopped, = result['findings']
    assert not result['balanced'] and stopped['check'] == balance_checker.COULD_NOT_RUN and stopped['model'] == 'gl'
    assert 'General ledger' in stopped['message'] and 'zz the table is missing' in stopped['message']
    assert result['checked']['gl'] == {'could_not_run': True} and set(result['checked']) == set(balance_checker.AREAS)
    printed, left = _command()
    assert left == 1 and printed['counts'] == {balance_checker.COULD_NOT_RUN: 1}
    html = _page()['html']
    assert 'Not verified.' in html and 'zz the table is missing' in html and 'The books balance' not in html
    gl = [k for k, v in balance_checker.EXPLAINED.items() if v[0] == 'gl']
    assert html.count('class="state-could-not-run">could not run<') == len(gl)
    assert html.count('class="state-clean">clean<') == len(balance_checker.EXPLAINED) - 1 - len(gl)


def test_the_list_of_ended_documents_is_not_known_when_its_check_stopped(monkeypatch):
    def broken():
        raise RuntimeError('zz')
    monkeypatch.setattr(balance_checker, 'check_ended_documents', broken)
    html = balance_report.page(balance_checker.check_balances(), {})
    assert 'Not known: the check of documents that ended did not run.' in html and 'None: no void' not in html


# ── every kind, drawn ──

def _text(words):
    from django.utils.html import conditional_escape
    return str(conditional_escape(words))


def test_every_kind_of_difference_is_drawn_with_its_name_its_coaching_and_its_figures():
    kinds = [k for k in balance_checker.EXPLAINED if k not in (balance_checker.COULD_NOT_RUN, balance_checker.COULD_NOT_READ)]
    findings = [balance_checker._finding(kind, 'gl_journal', None, f'zz <b>message</b> {n}', have=n + 2, expect=2)
                for n, kind in enumerate(kinds, start=1)]
    result = {'balanced': False, 'database': 'zz', 'dt_checked': '2026-12-29T18:00:00Z', 'scope': [],
              'checked': dict.fromkeys(balance_checker.AREAS, {}), 'counts': {}, 'findings': findings}
    laid = balance_report.laid_out(result)
    assert [c['check'] for c in laid['checks']] == kinds + [balance_checker.COULD_NOT_READ] and laid['verdict'] == 'not balanced'
    assert {c['state'] for c in laid['checks'] if c['advice']} == {'to look at'}
    assert {c['check'] for c in laid['checks'] if c['advice']} == set(balance_checker.ADVISORY)
    assert laid['differences'] + laid['advice'] == len(kinds)
    html = balance_report.page(result, {'name': 'zz Co'})
    for n, kind in enumerate(kinds, start=1):
        _, name, coaching = balance_checker.EXPLAINED[kind]
        assert html.count(_text(name)) == 2 and _text(coaching) in html, kind
        assert f'zz &lt;b&gt;message&lt;/b&gt; {n}<' in html                  # stored words are text, never markup
        assert f'<td class="text-right">{n + 2}.00</td><td class="text-right">2.00</td><td class="text-right">{n}.00</td>' in html
    assert '<b>message' not in html and '2026-12-29 18:00:00 UTC' in html


def test_only_advice_is_still_balanced_and_says_what_to_look_at():
    result = {'balanced': True, 'database': 'zz', 'dt_checked': '2026-12-29T18:00:00Z', 'scope': [],
              'checked': dict.fromkeys(balance_checker.AREAS, {}), 'counts': {},
              'findings': [balance_checker._finding('line_cost_zero', 'order_line', 7, 'zz', have=0, expect=4)]}
    html = balance_report.page(result, {})
    assert 'The books balance.' in html and '1 item(s) to look at are listed as advice' in html and '1 to look at' in html


def test_a_kind_with_no_words_is_still_shown():
    result = {'balanced': False, 'database': 'zz', 'dt_checked': '2026-12-29T18:00:00Z', 'scope': [],
              'checked': dict.fromkeys(balance_checker.AREAS, {}), 'counts': {},
              'findings': [balance_checker._finding('zz.new_kind', 'item', None, 'zz new', have=3, expect=1)]}
    html = balance_report.page(result, {})
    assert 'Not balanced: 1 difference(s)' in html and 'zz.new_kind' in html and 'No words are written' in html


# ── an installation that already has its reports ──

def test_an_installation_gets_the_report_once_and_keeps_its_own():
    import importlib
    from django.apps import apps
    from apps.core.models import Report
    moved = importlib.import_module('apps.core.migrations.0130_balance_check_for_an_installation')
    ships = shipped_report('RPT-BALANCE-CHECK')
    same = [k for k in ships if k not in ('uuid', 'refs', 'metadata', 'prefs')]
    assert {k: moved.REPORT[k] for k in same} == {k: ships[k] for k in same} and moved.REPORT['uuid'] == ships['uuid']
    run_it = lambda: moved.forward(apps, None)  # noqa: E731
    Report.objects.all().delete()
    run_it()
    assert not Report.objects.exists(), 'a new installation is given it by its package'
    other = Report.objects.create(ida='520', name='Trial Balance', target_model='gl_journal')
    run_it(); run_it()                                        # twice: one record
    row = Report.objects.get(ida='RPT-BALANCE-CHECK')
    assert Report.objects.count() == 2 and row.is_active and row.dt_created > 0
    assert {k: getattr(row, k) for k in same} == {k: ships[k] for k in same} and str(row.uuid) == ships['uuid']
    assert balance_report.is_this(row) and _run(_client('accounting')).status_code == 200
    for own in ({'ida': 'RPT-BALANCE-CHECK'}, {'uuid': ships['uuid']}):       # the company's own, by either key, is left
        Report.objects.exclude(pk=other.pk).delete()
        Report.objects.create(**{'ida': 'zz-own', **own}, name='Our own', target_model='gl_journal', is_active=False)
        run_it()
        assert [(r.name, r.is_active) for r in Report.objects.exclude(pk=other.pk)] == [('Our own', False)]
    assert moved.Migration.operations[0].reverse_code is moved.migrations.RunPython.noop


def test_a_record_that_could_not_be_read_is_never_a_clean_run():
    """The only finding is a figure that is no number: nothing differs, and the run is still not called balanced."""
    from apps.products.models import Item
    bad = Item.objects.create(name='zz unreadable', ida='ZZ-BAD')
    Item.objects.filter(pk=bad.pk).update(quantity={'on_hand': 'abc'})
    result = balance_checker.check_balances()
    assert [f['check'] for f in result['findings']] == [balance_checker.COULD_NOT_READ] and not result['balanced']
    html = balance_report.page(result, {})
    assert 'Not verified.' in html and '1 record(s) hold something that is no number' in html and 'The books balance' not in html
    assert 'class="state-not-read">1 not read<' in html and _text(balance_checker.EXPLAINED[balance_checker.COULD_NOT_READ][2]) in html
    assert f'/item/{bad.pk}">item ZZ-BAD</a>' in html and _text("'abc' is not a number") in html
