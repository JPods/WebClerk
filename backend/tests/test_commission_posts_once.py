"""A sale's commission is in the GL once (L2p-001, L2p-002, L2p-003): it posts with its invoice and
nowhere else, unjournalize takes it back, and a posted commission is not set again."""
import pytest

from apps.accounts.models import GlJournal
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine
from apps.transactions.services.pricing.commission_compute import accrue_commission, populate_transaction_commission
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def buyer(chart_of_accounts):
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    rep = OrgBase.objects.create(company='Ten Percent Rep', org_type='rep', is_active=True,
                                 financial={'rep': {'commissions': {'rate_pct': 10, 'basis': 'revenue'}}})
    return OrgBase.objects.create(company='Commission Buyer', org_type='customer', is_active=True,
                                  refs={'links': {'reps': [{'id': rep.pk}]}})


def _document(buyer, header, line, key, unit=100.0):
    doc = header.objects.create(customer_id=buyer.pk, terms='N30', status='released', finance={'sales_tax_rate': 0})
    line.objects.create(**{key: doc}, quantity={'active': 1}, cost={'unit': 0}, price={'unit': unit, 'precision': 2})
    assert populate_transaction_commission(Actor.system(), doc.pk, key)['header_total'] == unit / 10
    doc.refresh_from_db()
    return doc


def _invoice(buyer):
    return _document(buyer, Invoice, InvoiceLine, 'invoice')


def _run(verb, invoice, payload=None):
    out = run_command(Actor.system(), verb, 'invoice', invoice.pk, payload or {})
    invoice.refresh_from_db()
    return out


def _expense(invoice):
    """What the GL holds of the invoice's commission: debits less credits on the expense side."""
    rows = GlJournal.objects.filter(source_id=invoice.pk, source_model__startswith='invoice_commission')
    expense = {r.account for r in rows if r.debit and r.source_model == 'invoice_commission'}
    return sum(float(r.debit or 0) - float(r.credit or 0) for r in rows if r.account in expense)


def test_unjournalize_takes_the_commission_back_and_the_corrected_figure_posts(buyer):
    invoice = _invoice(buyer)
    _run('journalize', invoice)
    assert invoice.commission['accrued'] is True and _expense(invoice) == 10.0

    _run('unjournalize', invoice, {'reason': 'wrong price'})
    assert invoice.commission['accrued'] is False and invoice.commission['dt_accrued'] == 0
    assert _expense(invoice) == 0.0
    assert [e['source'] for e in invoice.comments['process']][-1] == 'unjournalize'

    line = invoice.lines.get()
    line.price = {**line.price, 'unit': 200.0}
    line.save()
    invoice.refresh_from_db()
    assert invoice.commission['total'] == 20.0
    _run('journalize', invoice)
    assert _expense(invoice) == 20.0


def test_populate_is_refused_once_the_commission_is_posted(buyer):
    invoice = _invoice(buyer)
    _run('journalize', invoice)
    with pytest.raises(Refused) as refused:
        populate_transaction_commission(Actor.system(), invoice.pk, 'invoice')
    assert refused.value.code == 'commission_posted' and 'Unjournalize' in refused.value.message
    invoice.refresh_from_db()
    assert invoice.commission['accrued'] is True

    _run('unjournalize', invoice, {'reason': 'wrong rep'})
    populate_transaction_commission(Actor.system(), invoice.pk, 'invoice')
    _run('journalize', invoice)
    assert _expense(invoice) == 10.0


def test_a_cleared_mark_never_posts_a_second_set(buyer):
    """What Populate used to leave behind: rows standing in the GL, the mark false."""
    invoice = _invoice(buyer)
    _run('journalize', invoice)
    Invoice.objects.filter(pk=invoice.pk).update(commission={**invoice.commission, 'accrued': False})
    assert 'already in the GL' in accrue_commission(invoice.pk)['error']
    assert _expense(invoice) == 10.0


def test_commission_posts_with_the_invoice_only(buyer):
    invoice = _invoice(buyer)
    assert 'not journalized' in accrue_commission(invoice.pk)['error']
    assert _expense(invoice) == 0.0


def test_an_order_posts_none_and_no_request_asks_for_it(buyer, client, django_user_model):
    order = _document(buyer, Order, OrderLine, 'order')
    sign_in(client, django_user_model.objects.create_user(email='books@test.com', password='x', username='', role='accounting'))
    answer = client.post('/wcapi/_manage/', {'action': 'accrue_commission', 'params': {
        'transaction_id': order.pk, 'model_name': 'order'}}, content_type='application/json')
    assert answer.status_code >= 400, answer.content
    assert not GlJournal.objects.filter(source_model='order_commission').exists()


def test_an_older_double_posting_is_taken_back_whole(buyer):
    invoice = _invoice(buyer)
    _run('journalize', invoice)
    for row in list(GlJournal.objects.filter(source_id=invoice.pk, source_model='invoice_commission')):
        GlJournal.objects.create(ida=row.ida, account=row.account, debit=row.debit, credit=row.credit, type=row.type,
                                 source='automation', source_id=invoice.pk, source_model='invoice_commission')
    assert _expense(invoice) == 20.0
    _run('unjournalize', invoice, {'reason': 'posted twice'})
    assert _expense(invoice) == 0.0


def test_a_commission_that_does_not_post_is_told(buyer, monkeypatch):
    from apps.transactions.services.pricing import commission_compute
    invoice = _invoice(buyer)

    def broken(_invoice_id):
        raise ValueError('no account for commission')
    monkeypatch.setattr(commission_compute, 'accrue_commission', broken)
    out = _run('journalize', invoice)
    assert invoice.dt_journaled and any('no account for commission' in m for m in out['messages'])


def test_a_commission_left_behind_by_an_older_unjournalize_has_a_way_out(buyer, monkeypatch):
    """Until this release unjournalize left the commission in the GL."""
    invoice = _invoice(buyer)
    from apps.transactions.services.pricing import commission_compute
    _run('journalize', invoice)
    with monkeypatch.context() as before:
        before.setattr(commission_compute, 'reverse_commission', lambda *args, **kwargs: 0)
        _run('unjournalize', invoice, {'reason': 'as it was then'})
    assert not invoice.dt_journaled and _expense(invoice) == 10.0
    with pytest.raises(Refused) as refused:
        populate_transaction_commission(Actor.system(), invoice.pk, 'invoice')
    assert 'journalize it, then unjournalize it' in refused.value.message
    _run('journalize', invoice)
    assert _expense(invoice) == 10.0
    _run('unjournalize', invoice, {'reason': 'as coached'})
    assert _expense(invoice) == 0.0
    populate_transaction_commission(Actor.system(), invoice.pk, 'invoice')


def test_a_commission_that_names_no_rep_is_refused_and_never_posts(buyer):
    """L2p-005: comm% typed on a line with no rep was summed under rep 0 and posted as 'Rep #?'."""
    invoice = _invoice(buyer)
    line = invoice.lines.get()
    named = line.commission
    line.commission = {**named, 'reps': [{'rate_pct': 5, 'amount': 5}]}
    with pytest.raises(Refused) as refused:
        line.save()
    assert refused.value.code == 'commission_names_no_rep' and 'Populate Commission' in refused.value.message
    # One stored before this release: the line can still change, and the post leaves it out and says so.
    type(line).objects.filter(pk=line.pk).update(commission=line.commission)
    line = invoice.lines.get()
    line.item = {**(line.item or {}), 'description': 'Changed'}
    line.save()
    out = _run('journalize', invoice)
    assert 'names none' in out['messages'][-1] and _expense(invoice) == 0
    line.commission = {**named, 'reps': [{'rate_pct': 0, 'amount': 0}]}
    from apps.transactions.models.base_line_model import assert_commission_names_a_rep
    assert_commission_names_a_rep(line)               # 0 clears it
