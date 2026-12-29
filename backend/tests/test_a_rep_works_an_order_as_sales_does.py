"""A rep edits and runs a quote or order as sales does, short of the invoice (Q742, Bill 2026-12-26: "Reps have
to act like staff relative to taking orders ... They can just not process them into invoices"; Q743: "they need
to do what is necessary to close the order, even changing their commission", and "cut off rep editing once an
order has an invoice. The issue has changed from booking orders to operations")."""
import copy
import importlib
import json

import pytest
from django.db import transaction

from apps.core.models import Setting
from apps.core.services import access
from apps.core.services.verbs import COMMANDS
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine, Package, Quote, QuoteLine
from tests.command_roles import login, rep_of, run, shipped_access  # noqa: F401  the fixture
from tests.shipped_reports import BACKEND

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('shipped_access')]
KINDS = {'quote': (Quote, QuoteLine), 'order': (Order, OrderLine)}
BUNDLES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json')


def _entry(rep_id, rate, **more):
    return {'rep_id': rep_id, 'name': f'Rep {rep_id}', 'rate_pct': rate, 'split_pct': 100, 'level_factor': 1,
            'basis': 'revenue', 'amount': rate, **more}


def _commission(*entries, **more):
    return {'reps': list(entries), 'total': sum(e['amount'] for e in entries), 'basis': 'revenue', 'accrued': False, **more}


@pytest.fixture
def desk():
    customer = OrgBase.objects.create(org_type='customer', company='Mine Co', security_level=1)
    person, client = rep_of(customer)
    other = OrgBase.objects.create(org_type='rep', company='Other Rep', security_level=1)
    return {'client': client, 'mine': person.rep_id, 'other': other.pk, 'customer': customer, 'sales': login('sales')[1],
            'theirs': OrgBase.objects.create(org_type='customer', company='Theirs Co', rep_id=other.pk, security_level=1)}


def _document(desk, model, commission=None, **more):
    """A document of the rep's with one line: 2 at 50, which cost 30."""
    header, line = KINDS[model]
    doc = header.objects.create(**{'customer_id': desk['customer'].pk, 'rep_id': desk['mine'], 'security_level': 1,
                                   'finance': {'sales_tax_rate': 0}, 'commission': commission or {}, **more})
    row = line.objects.create(**{model: doc}, line_number=1, quantity={'active': 2, 'remaining': 2}, commission=commission or {},
                              price={'unit': 50.0, 'precision': 2}, cost={'unit': 30.0})
    return doc, row


def _put(client, model, doc, **body):
    doc.refresh_from_db()
    return client.put(f'/wcapi/{model}/{doc.pk}/', {'version': doc.version, **body}, format='json')


def _rates(held):
    return {e['rep_id']: e['rate_pct'] for e in held['reps']}


# ── what a rep edits is what sales edits ──

@pytest.mark.parametrize('model', list(KINDS))
def test_the_shipped_rep_edits_a_quote_or_order_leaf_for_leaf_as_sales_does(model):
    held = access.model_access(model)
    assert held['rep']['edit'] == held['sales']['edit'] and held['rep']['create'] is held['sales']['create'] is True
    assert {'lines.cost.unit', 'shipping.costs.freight', 'lines.commission.basis', 'lines.commission.reps',
            'commission.reps'} <= set(held['rep']['edit'])
    assert held['rep']['delete'] is False


@pytest.mark.parametrize('name', BUNDLES)
def test_every_shipped_file_gives_the_rep_the_sales_list(name):
    seen = 0
    for row in json.loads((BACKEND / name).read_text())['settings']:
        if row['purpose'] == 'wc:model' and row.get('parent_model') in KINDS:
            roles = row['config']['access']['roles']
            assert roles['rep']['edit'] == roles['sales']['edit'] != [], row['parent_model']
            assert roles['rep']['create'] is roles['sales']['create'] is True and roles['rep']['edit_scope'] == access.REP_SCOPES[row['parent_model']]['edit_scope']
            seen += 1
    assert seen


@pytest.mark.parametrize('model', list(KINDS))
def test_a_rep_sets_cost_freight_and_commission_and_they_stand(desk, model):
    doc, line = _document(desk, model, _commission(_entry(desk['mine'], 5)))
    mine = _entry(desk['mine'], 10, basis='margin')
    answer = _put(desk['client'], model, doc, shipping={'costs': {'freight': 12.5}}, lines=[
        {'id': line.pk, 'cost': {'unit': 20}, 'commission': {'basis': 'margin', 'reps': [mine]}, '_dirty': True}])
    assert answer.status_code == 200 and 'Not saved' not in str(answer.content), answer.content
    doc.refresh_from_db(); line.refresh_from_db()
    assert line.cost['unit'] == 20 and doc.shipping['costs']['freight'] == 12.5
    assert (line.commission['basis'], line.commission['reps'][0]['amount']) == ('margin', 6.0)      # 10% of 100 less 40
    assert doc.totals['cost'] == 40 and doc.commission['total'] == 6.0


# ── another rep's share, which this rep is not shown ──

@pytest.mark.parametrize('model', list(KINDS))
def test_a_rep_changes_their_own_share_and_the_hidden_one_stands(desk, model):
    doc, line = _document(desk, model, _commission(_entry(desk['other'], 7, override_reason='private'), _entry(desk['mine'], 5)))
    answer = _put(desk['client'], model, doc, lines=[
        {'id': line.pk, 'commission': {'reps': [_entry(desk['mine'], 9)]}, '_dirty': True}])
    assert answer.status_code == 200 and 'private' not in str(answer.content), answer.content
    line.refresh_from_db(); doc.refresh_from_db()
    assert [e['rep_id'] for e in line.commission['reps']] == [desk['other'], desk['mine']]
    assert _rates(line.commission) == {desk['other']: 7, desk['mine']: 9} and line.commission['total'] == 16.0
    assert line.commission['basis'] == 'revenue' and doc.commission['total'] == 16.0


@pytest.mark.parametrize('sent', [{'commission': {'reps': []}}, {'commission.reps': []}, {'commission': None},
                                  {'commission': {'mode': 'delete'}}])
def test_no_way_of_sending_it_removes_a_share_the_rep_is_not_shown(desk, sent):
    doc = Order.objects.create(customer_id=desk['customer'].pk, rep_id=desk['mine'], security_level=1,
                               commission=_commission(_entry(desk['other'], 7), _entry(desk['mine'], 5)))
    _put(desk['client'], 'order', doc, attention='Ann', **sent)
    doc.refresh_from_db()
    assert desk['other'] in _rates(doc.commission) and _rates(doc.commission)[desk['other']] == 7


def test_a_rep_who_names_a_hidden_share_or_its_basis_is_told_it_was_not_saved(desk):
    doc, line = _document(desk, 'order', _commission(_entry(desk['other'], 7), _entry(desk['mine'], 5)))
    answer = _put(desk['client'], 'order', doc, lines=[{'id': line.pk, '_dirty': True, 'commission': {
        'basis': 'margin', 'reps': [_entry(desk['mine'], 6), _entry(desk['other'], 1)]}}])
    assert answer.status_code == 200 and 'another rep shares' in str(answer.content), answer.content
    line.refresh_from_db()
    assert _rates(line.commission) == {desk['other']: 7, desk['mine']: 6} and line.commission['basis'] == 'revenue'


def test_a_rate_typed_on_a_line_that_names_no_rep_is_the_reps_own(desk):
    doc, line = _document(desk, 'order')
    answer = _put(desk['client'], 'order', doc, lines=[
        {'id': line.pk, '_dirty': True, 'commission': {'basis': 'revenue', 'reps': [{'rate_pct': 5, 'split_pct': 100, 'level_factor': 1}]}}])
    assert answer.status_code == 200, answer.content
    line.refresh_from_db()
    assert _rates(line.commission) == {desk['mine']: 5}
    assert answer.json()['data']['record']['commission']['total'] == 5.0


def test_sales_still_changes_every_share(desk):
    doc, line = _document(desk, 'order', _commission(_entry(desk['other'], 7), _entry(desk['mine'], 5)))
    assert _put(desk['sales'], 'order', doc, lines=[
        {'id': line.pk, 'commission': {'basis': 'margin', 'reps': [_entry(desk['other'], 1)]}, '_dirty': True}]).status_code == 200
    line.refresh_from_db()
    assert _rates(line.commission) == {desk['other']: 1} and line.commission['basis'] == 'margin'


# ── what the line grid sends when a discount and a rate are typed (LineCardTyping.test.tsx) ──

@pytest.mark.parametrize('model', list(KINDS))
@pytest.mark.parametrize('who', ['sales', 'client'])
def test_a_discount_and_a_rate_typed_on_a_line_are_stored_and_the_totals_are_the_servers(desk, model, who):
    doc, line = _document(desk, model, _commission(_entry(desk['mine'], 5)))
    # As the browser sends it: the discount a typed discounted price of 40 gives, a flat discount given way,
    # the rate with the browser's own preview of the amount, and the totals it showed. The preview is wrong
    # here on purpose: the server's figures are the ones kept.
    typed = {'id': line.pk, '_dirty': True, 'price': {'unit': 50, 'precision': 2, 'discount_percent': 20, 'discount_amount': 0},
             'commission': {'basis': 'revenue', 'total': 99, 'reps': [_entry(desk['mine'], 10, amount=99)]},
             'totals': {'amount': 999, 'discounted_unit': 1}}
    answer = _put(desk[who], model, doc, lines=[typed])
    assert answer.status_code == 200 and 'Not saved' not in str(answer.content), answer.content
    doc.refresh_from_db(); line.refresh_from_db()
    assert (line.price['unit'], line.price['discount_percent']) == (50, 20)
    assert (line.totals['discounted_unit'], line.totals['amount'], doc.totals['amount']) == (40, 80, 80)    # 2 at 40
    assert _rates(line.commission) == {desk['mine']: 10}
    assert (line.commission['reps'][0]['amount'], line.commission['total'], doc.commission['total']) == (8.0, 8.0, 8.0)
    assert answer.json()['data']['record']['totals']['amount'] == 80


@pytest.mark.parametrize('typed', [150, -10, 100.01])
@pytest.mark.parametrize('sent', ['web', 'model'])
def test_a_discount_percent_outside_0_to_100_is_refused_in_words_whichever_way_it_comes(desk, typed, sent):
    """150 gave a negative discounted unit and -10 was read as no discount, both saved without a word."""
    doc, line = _document(desk, 'order')
    if sent == 'model':
        from apps.core.services.door import Refused
        line.price = {**line.price, 'discount_percent': typed}
        with pytest.raises(Refused) as refused:
            line.save()
        code, said = refused.value.code, refused.value.message
    else:
        answer = _put(desk['sales'], 'order', doc, lines=[{'id': line.pk, '_dirty': True, 'price': {'unit': 50, 'discount_percent': typed}}])
        assert answer.status_code == 400, answer.content
        code, said = answer.json()['error']['code'], str(answer.content)
    assert code == 'discount_percent_out_of_range'
    assert f'{typed:g}' in said and 'from 0 to 100' in said and 'unit_price' in said
    line.refresh_from_db(); doc.refresh_from_db()
    assert line.price.get('discount_percent', 0) == 0 and (doc.totals or {}).get('amount', 100) == 100


@pytest.mark.parametrize('typed', [0, 100, 12.5])
def test_a_discount_percent_of_0_to_100_is_saved(desk, typed):
    doc, line = _document(desk, 'order')
    assert _put(desk['sales'], 'order', doc, lines=[{'id': line.pk, '_dirty': True, 'price': {'unit': 50, 'discount_percent': typed}}]).status_code == 200
    line.refresh_from_db()
    assert line.price['discount_percent'] == typed


# ── what a rep still may not do ──

@pytest.mark.parametrize('model', list(KINDS))
def test_a_rep_reassigns_no_document_and_takes_none_for_another_reps_customer(desk, model):
    doc, _line = _document(desk, model)
    for body in ({'rep_id': desk['other']}, {'customer_id': desk['theirs'].pk}):
        assert _put(desk['client'], model, doc, **body).status_code == 403, body
    new = KINDS[model][0].objects.get(pk=desk['client'].post(f'/wcapi/{model}/', {}, format='json').json()['data']['id'])
    assert new.rep_id == desk['mine'] and _put(desk['client'], model, new, customer_id=desk['theirs'].pk).status_code == 403
    # On their customer and not on the document: seen, and naming themselves on it is no way in.
    others, line = _document(desk, model, rep_id=desk['other'])
    for body in ({'attention': 'x'}, {'rep_id': desk['mine']},
                 {'lines': [{'id': line.pk, '_dirty': True, 'commission': {'reps': [_entry(desk['mine'], 50)]}}]}):
        assert _put(desk['client'], model, others, **body).status_code == 403, body
    doc.refresh_from_db(); others.refresh_from_db()
    assert (doc.rep_id, doc.customer_id, others.rep_id) == (desk['mine'], desk['customer'].pk, desk['other'])


# ── once it is invoiced ──

def _invoiced(how, doc, line):
    """An invoice of the order found by its parent, by a line, or by a package alone."""
    if how == 'parent':
        return Invoice.objects.create(parent_model='order', parent_id=doc.pk, status='void')
    invoice = Invoice.objects.create()
    if how == 'line':
        InvoiceLine.objects.create(invoice=invoice, line_number=1, refs={'source': {'order_line_id': line.pk}})
    else:
        Package.objects.create(order_id=doc.pk, invoice_id=invoice.pk, status='closed')
    return invoice


@pytest.mark.parametrize('how', ['parent', 'line', 'package'])
def test_the_invoices_that_keep_an_order_from_deletion_end_a_reps_edits(desk, how):
    doc, line = _document(desk, 'order')
    clear, _line = _document(desk, 'order')
    _invoiced(how, doc, line)
    client = desk['client']
    for answer in (_put(client, 'order', doc, attention='x'), run(client, 'order', doc.pk, 'recalc'),
                   _put(client, 'order', doc, lines=[{'id': line.pk, 'cost': {'unit': 1}, '_dirty': True}])):
        assert answer.status_code == 403 and answer.json()['error']['code'] == 'order_has_invoices', answer.content
        assert 'operations' in answer.json()['message'] and 'sales manager' in answer.json()['message']
    seen = client.get(f'/wcapi/order/{doc.pk}/')
    assert seen.status_code == 200 and seen.json()['data']['may_edit'] is False
    assert _put(desk['sales'], 'order', doc, attention='Sales').status_code == 200
    from apps.transactions.services.fulfillment.packages import OrderHasInvoices
    if how == 'parent':         # that invoice is void: it ends the rep's edits, and no longer keeps the order (Bill, 2026-12-29)
        Order.objects.get(pk=doc.pk).delete()
    else:
        with pytest.raises(OrderHasInvoices), transaction.atomic():
            Order.objects.get(pk=doc.pk).delete()
    # Another order of theirs, with none, is not touched by it.
    assert _put(client, 'order', clear, attention='x').status_code == 200
    Order.objects.get(pk=clear.pk).delete()


# ── the commands ──

#: What a rep may run on a quote or order, because sales may and it is taking the order.
RUNS = {('order', v) for v in ('clone', 'close', 'complete', 'hold', 'lock', 'packed', 'recalc', 'release', 'time_line', 'unlock')} \
    | {('quote', v) for v in ('clone', 'close', 'hold', 'lock', 'recalc', 'release', 'to_order', 'unlock')} \
    | {(m, v) for m in KINDS for v in ('ask_set', 'sign_off')}                      \
    | {(m, 'email_document') for m in KINDS}                                               # to its customer (Q848)
#: What a rep is refused: it makes an invoice, packs and ships, or takes cash (Q742) ...
NOT_A_REPS = {('order', 'to_invoice'), ('quote', 'to_invoice'), ('order', 'pack'), ('order', 'packing'), ('order', 'pick'),
              ('order', 'add_cash')} \
    | {(m, 'acknowledge_credit') for m in KINDS}                                          # an employee's word
#: ... or it makes, changes or reads records of a kind a rep has no access to: purchases, hours.
ANOTHER_KIND = {('order', 'to_purchase'), ('order', 'add_time'), ('order', 'time_waiting')}
#: What reps are paid is accounting's, unless the company opens it to its employees (Q566): not sales' either.
ACCOUNTINGS = {(m, 'populate_commission') for m in KINDS}


def test_every_command_on_a_quote_or_order_is_classed():
    assert {c for c in COMMANDS if c[0] in KINDS} == RUNS | NOT_A_REPS | ANOTHER_KIND | ACCOUNTINGS


@pytest.mark.parametrize('model, verb', sorted(ACCOUNTINGS))
def test_accountings_commands_are_neither_a_reps_nor_sales(desk, model, verb):
    doc, _line = _document(desk, model)
    assert [run(desk[who], model, doc.pk, verb, {}).status_code for who in ('client', 'sales')] == [403, 403]


@pytest.mark.parametrize('model, verb', sorted(RUNS))
def test_a_rep_is_answered_as_sales_is(desk, model, verb):
    body = {'reason': 'why', 'status': 'canceled'}
    answers = []
    for who in ('client', 'sales'):
        doc, _line = _document(desk, model)
        answers.append(run(desk[who], model, doc.pk, verb, dict(body)))
    rep, sales = answers
    assert rep.status_code == sales.status_code, (rep.content, sales.content)
    assert (rep.json().get('error') or {}).get('code') == (sales.json().get('error') or {}).get('code')
    assert rep.status_code != 403 or verb == 'unlock'                        # an admin's, for either


@pytest.mark.parametrize('model, verb', sorted(NOT_A_REPS | ANOTHER_KIND))
def test_a_rep_is_refused_what_is_not_taking_the_order(desk, model, verb):
    doc, _line = _document(desk, model)
    before = Invoice.objects.count()
    assert run(desk['client'], model, doc.pk, verb, {}).status_code == 403
    assert run(desk['sales'], model, doc.pk, verb, {}).status_code != 403
    assert model == 'quote' or not Invoice.objects.filter(parent_id=doc.pk, rep_id=None).exists()
    assert Invoice.objects.count() <= before + 1                             # sales' own, if it was made


@pytest.fixture
def runs_after_commit(django_capture_on_commit_callbacks, monkeypatch):
    """What waits for the commit is run as each command ends (as in test_email_documents_from_a_report, for all of its tests)."""
    from apps.core.services import verbs
    real = verbs.run_command

    def command(*args):
        with django_capture_on_commit_callbacks(execute=True):
            return real(*args)
    monkeypatch.setattr(verbs, 'run_command', command)


def _emailed(client, model, *ids):
    answer = client.post('/wcapi/_manage/', {'action': 'email_documents', 'params': {'model': model, 'ids': list(ids)}}, format='json')
    return answer.status_code, answer.json().get('data')


@pytest.mark.parametrize('way', ['command', 'report'])
@pytest.mark.parametrize('model', sorted(KINDS))
def test_a_rep_emails_their_own_quote_or_order_and_no_other(desk, model, way, mailoutbox, runs_after_commit):
    """Bill, Q848: "yes". Theirs by the scope every command of theirs goes by, and stamped by name, never address."""
    from apps.core.models import Contact
    rep = Contact.objects.get(rep_id=desk['mine'])
    buyer = Contact.objects.create(email='buyer@customer.test', name_first='Real', name_last='Buyer')
    doc, _line = _document(desk, model, contact_id=buyer.pk, status='released')
    foreign, _line = _document(desk, model, contact_id=buyer.pk, status='released')
    KINDS[model][0].objects.filter(pk=foreign.pk).update(rep_id=desk['other'], customer_id=desk['theirs'].pk)

    def send(who, record):
        if way == 'command':
            return run(desk[who], model, record.pk, 'email_document', {}).status_code == 200
        return bool(_emailed(desk[who], model, record.pk)[1]['sent'])
    assert send('client', doc) and not send('client', foreign)
    assert len(mailoutbox) == 1 and mailoutbox[0].to == ['buyer@customer.test']
    doc.refresh_from_db()
    foreign.refresh_from_db()
    line, = [c for c in doc.comments['public'] if c.get('source') == 'email']
    assert line['user'] == 'Rep Tester' and line['user_id'] == rep.pk and rep.email not in json.dumps(doc.comments['public'])
    assert 'Emailed' not in json.dumps(foreign.comments)
    Contact.objects.filter(pk=rep.pk).update(name_first='', name_last='')       # with no name: the role
    assert send('client', doc)
    doc.refresh_from_db()
    assert [c['user'] for c in doc.comments['public']] == ['Rep Tester', 'rep']
    KINDS[model][0].objects.filter(pk=doc.pk).update(status='on-hold')          # held as for anyone
    assert not send('client', doc) and len(mailoutbox) == 2


def test_a_rep_emails_no_invoice(desk, mailoutbox, django_capture_on_commit_callbacks):
    invoice = Invoice.objects.create(customer_id=desk['customer'].pk, rep_id=desk['mine'], security_level=1, status='released')
    with django_capture_on_commit_callbacks(execute=True):
        assert run(desk['client'], 'invoice', invoice.pk, 'email_document', {}).status_code == 403
        status, answer = _emailed(desk['client'], 'invoice', invoice.pk)
    assert status == 200 and answer['sent'] == [] and len(answer['refused']) == 1 and mailoutbox == []


@pytest.mark.parametrize('role', ['agent', 'customer', 'buyer', 'vendor', 'manufacturer', 'assignee'])
def test_no_other_outside_login_emails_a_quote_or_order(desk, role, mailoutbox):
    client = login(role)[1]
    for model in KINDS:
        doc, _line = _document(desk, model)
        assert run(client, model, doc.pk, 'email_document', {}).status_code in (403, 404)
        assert _emailed(client, model, doc.pk)[0] == 403
    assert mailoutbox == []


def test_a_rep_is_listed_the_email_of_a_quote_and_an_order(desk):
    from apps.core.models import Report
    from apps.core.services.door import Actor
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.models import Contact
    for model in ('quote', 'order', 'invoice'):
        Report.objects.create(ida=f'RPT-{model.upper()}-EMAIL', name=model, target_model=model, config={'action': 'email_documents', 'params': {'model': model}})
    rep = Actor(user=Contact.objects.get(rep_id=desk['mine']), kind='user')
    assert set(visible_queryset('report', actor=rep)[1].filter(ida__endswith='-EMAIL').values_list('target_model', flat=True)) == {'quote', 'order'}


# ── installed databases ──

def _access(edit, sales=('@all',), view=('@all',), **sets):
    leaves = ['commission.total', 'cost.unit', 'ida']
    return {'sets': {'all': leaves, **sets}, 'roles': {
        'admin': {'view': ['@all'], 'edit': ['@all']}, 'sales': {'view': ['@all'], 'edit': list(sales)},
        'rep': {'view': list(view), 'edit': list(edit)}}}


def test_the_rule_replaces_only_its_own_lists():
    narrowed = {'all_less_cost_margin_commission': ['ida']}
    was = _access(['@all_less_cost_margin_commission'], **narrowed)
    assert access.rep_edits_as_sales('order', was) == (_access(['@all']), None)
    assert access.rep_edits_as_sales('order', _access(['@all'])) == (_access(['@all']), None)
    assert access.rep_edits_as_sales('customer', was) == (was, None)                       # quotes and orders only
    # Sales narrowed by the company: the rep with it.
    ours = {'our_sales': ['ida', 'cost.unit']}
    assert access.rep_edits_as_sales('quote', _access(['@all'], ['@our_sales'], **ours))[0]['roles']['rep']['edit'] == ['@our_sales']
    for own in (['ida'], [], ['@our_reps'], ['@all_less_private'], ['@all_less_cost_margin_commission', 'cost.unit']):
        acc = _access(own, our_reps=['ida'], all_less_private=['ida'], **(narrowed if len(own) > 1 else {}))
        assert access.rep_edits_as_sales('order', acc) == (acc, own)
    hides = _access(['@all_less_cost_margin_commission'], view=['ida'], **narrowed)        # no edit of what they do not see
    assert access.rep_edits_as_sales('order', hides) == (hides, ['@all_less_cost_margin_commission'])


def test_the_migration_brings_an_installed_database_to_it_and_prints_a_companys_own(capsys):
    from django.apps import apps
    step = importlib.import_module('apps.core.migrations.0120_rep_edits_quotes_and_orders_as_sales_does')
    stored = {k: Setting.objects.get(purpose='wc:model', parent_model=k) for k in KINDS}
    shipped = copy.deepcopy(stored['order'].config['access'])
    older = copy.deepcopy(shipped)
    narrow = 'all_less_cost_margin_commission'
    older['sets'][narrow] = [p for p in older['sets']['all'] if access.figure_kind(p) not in ('cost', 'margin', 'commission', 'landed')]
    older['roles']['rep']['edit'] = [f'@{narrow}']
    own = copy.deepcopy(stored['quote'].config['access'])
    own['sets']['our_reps'] = ['attention']
    own['roles']['rep']['edit'] = ['@our_reps']
    for key, acc in (('order', older), ('quote', own)):
        Setting.objects.filter(pk=stored[key].pk).update(config={**stored[key].config, 'access': acc})
    step.forward(apps, None)
    said = capsys.readouterr().out
    held = lambda key: Setting.objects.get(pk=stored[key].pk).config['access']
    assert held('order') == shipped and held('quote') == own
    assert 'core.0120 order: a rep edits what sales does' in said
    assert "core.0120 quote: the company's own rep edit list is left alone" in said and 'seed_rep_access' in said
    step.forward(apps, None)
    assert held('order') == shipped and held('quote') == own and 'core.0120 order' not in capsys.readouterr().out
    access.clear_cache()
    assert access.model_access('quote')['rep']['edit'] == ['attention']
