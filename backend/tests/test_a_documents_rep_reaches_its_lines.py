"""The rep a person chooses on a screen reaches the lines (browser walk 2026-12-30, defect 22).

The customer form writes ``rep_id`` and so does the document's own form; Populate Commission read only the
customer's ``refs.links.reps``, which no screen writes, so no line ever carried a rep and no credit memo took a
commission back (Q876). The document's ``rep_id`` is "the rep credited with this document": Populate Commission
pays it, or the customer's ``rep_id``; reps that share a customer's sales (``refs.links.reps``) stand as before."""
import pytest

from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine
from tests.command_roles import login, result, run, shipped_access  # noqa: F401  (a fixture)

pytestmark = pytest.mark.django_db


def _rep(name, rate):
    return OrgBase.objects.create(security_level=1, company=name, org_type='rep', is_active=True,
                                  financial={'rep': {'commissions': {'rate_pct': rate, 'basis': 'revenue'}}})


def _buyer(**more):
    return OrgBase.objects.create(security_level=1, company='Harbor', org_type='customer', is_active=True, **more)


def _order(buyer, **more):
    doc = Order.objects.create(security_level=1, customer_id=buyer.pk, terms='N30', finance={'sales_tax_rate': 0}, **more)
    OrderLine.objects.create(order=doc, quantity={'active': 1}, price={'unit': 100})
    return doc


def _line_reps(doc):
    return [(r['name'], r['rate_pct'], r['amount']) for r in (doc.lines.get().commission or {}).get('reps') or []]


def test_the_rep_on_the_document_is_paid(shipped_access):  # noqa: F811
    rep = _rep('Prairie', 10)
    order = _order(_buyer(), rep_id=rep.pk)
    answer = result(run(login('accounting')[1], 'order', order.pk, 'populate_commission'))
    order.refresh_from_db()
    assert _line_reps(order) == [('Prairie', 10, 10.0)]
    assert order.commission['total'] == 10.0
    assert answer['populated'] is True
    assert answer['messages'] == [f'Commission on order {order.ida or order.pk}: Prairie 10.00']


def test_the_customers_rep_is_paid_when_the_document_names_none(shipped_access):  # noqa: F811
    rep = _rep('Prairie', 10)
    order = _order(_buyer(rep_id=rep.pk))
    result(run(login('accounting')[1], 'order', order.pk, 'populate_commission'))
    order.refresh_from_db()
    assert _line_reps(order) == [('Prairie', 10, 10.0)]


def test_reps_that_share_a_customer_stand_before_the_documents_rep():
    from apps.transactions.services.pricing.commission_compute import document_rep_ids, get_customer_rep_ids
    one, two, other = _rep('One', 10), _rep('Two', 10), _rep('Other', 50)
    buyer = _buyer(rep_id=other.pk, refs={'links': {'reps': [{'id': one.pk}, {'id': two.pk}]}})
    assert get_customer_rep_ids(buyer.pk) == [one.pk, two.pk]
    assert document_rep_ids(_order(buyer, rep_id=other.pk)) == [one.pk, two.pk]


def test_no_rep_anywhere_is_said_with_where_one_is_chosen(shipped_access):  # noqa: F811
    order = _order(_buyer())
    answer = result(run(login('accounting')[1], 'order', order.pk, 'populate_commission'))
    assert answer['populated'] is False
    assert 'names no rep' in answer['messages'][0] and 'rep_id' in answer['messages'][0]
    assert 'Populate Commission again' in answer['messages'][0]


def test_a_rep_whose_rate_is_zero_is_said(shipped_access):  # noqa: F811
    order = _order(_buyer(), rep_id=_rep('Free', 0).pk)
    answer = result(run(login('accounting')[1], 'order', order.pk, 'populate_commission'))
    assert answer['populated'] is False
    assert 'the commission rate of Free is 0' in answer['messages'][0]
    assert 'financial.rep.commissions.rate_pct' in answer['messages'][0]


def test_a_bare_credit_memo_takes_the_rep_the_customer_form_wrote(chart_of_accounts):
    """N3 of the walk: a negative invoice entered for a customer whose rep is in rep_id, the only place a screen puts it."""
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    buyer = _buyer(rep_id=_rep('Prairie', 10).pk)
    memo = Invoice.objects.create(customer_id=buyer.pk, terms='N30', status='new', finance={'sales_tax_rate': 0})
    out = save_record(Actor.system(), {'id': memo.pk, 'lines': [
        {'id': -1, 'quantity': {'active': -1}, 'cost': {'unit': 0}, 'price': {'unit': 100.0, 'precision': 2, 'is_fixed': True}}]},
        model_key='invoice')
    memo.refresh_from_db()
    assert _line_reps(memo) == [('Prairie', 10, -10.0)]
    assert any("takes back commission from this customer's reps: Prairie -10.00" in m for m in out.messages if isinstance(m, str))


def test_a_credit_memo_with_no_commission_is_told_when_its_document_names_a_rep(chart_of_accounts):
    """journalize's coaching reads the same reps Populate Commission would pay."""
    from apps.core.services.verbs import run_command
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    rep = _rep('Prairie', 10)
    memo = Invoice.objects.create(customer_id=_buyer().pk, terms='N30', status='released', finance={'sales_tax_rate': 0},
                                  rep_id=rep.pk)
    InvoiceLine.objects.create(invoice=memo, quantity={'active': -1}, cost={'unit': 0},
                               price={'unit': 100.0, 'precision': 2, 'is_fixed': True})
    save_record(Actor.system(), {'id': memo.pk, 'commission': {'reps': [], 'total': 0}}, model_key='invoice')
    memo.refresh_from_db()
    if (memo.lines.get().commission or {}).get('reps'):
        line = memo.lines.get()
        save_record(Actor.system(), {'id': memo.pk, 'commission': {'reps': [], 'total': 0}, 'lines': [
            {'id': line.pk, '_dirty': True, 'commission': {'reps': [], 'total': 0}}]}, model_key='invoice')
    out = run_command(Actor.system(), 'journalize', 'invoice', memo.pk, {})
    assert any('carries no commission' in m and 'Populate Commission' in m for m in out.get('messages') or [])
