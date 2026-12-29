"""An applied Cash posts when planned, and leaves a hold for released (Bill, Q826, Q827). The guard on a settled Cash
refused every change of its status, so one that was applied while it waited could never post."""
import pytest

from apps.core.models import Pending
from apps.core.services.door import Refused
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer
from tests.test_what_keeps_a_document_out_of_the_gl import _post, _refused, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
HOLDS = ('no-journal', 'signoff-request')


@pytest.fixture
def applied(admin):  # noqa: F811
    """A check of 100 saved at a status, then applied to an invoice of 100: every step a person's own."""
    def make(status):
        buyer = Customer.objects.create(company='Applied Buyer')
        invoice = save_record(admin, {
            'customer': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0}, 'status': 'released',
            'lines': [{'item': {'description': 'Work'}, 'quantity': {'active': 1}, 'price': {'unit': 100}}]},
            model_key='invoice').obj
        cash = save_record(admin, {'type': 'cash-in', 'amount': 100, 'method': 'check', 'customer': buyer.pk,
                                   'status': status}, model_key='cash').obj
        run_command(admin, 'apply_balance', 'invoice', invoice.pk, {'rule': 'cash', 'cash_id': cash.pk, 'amount': '100'})
        cash.refresh_from_db()
        invoice.refresh_from_db()
        assert cash.status == status and float(invoice.totals['balance']) == 0
        return cash, invoice
    return make


def _set(admin, cash, **values):  # noqa: F811
    save_record(admin, {'id': cash.pk, **values}, model_key='cash')
    cash.refresh_from_db()


def _unapply(admin, cash, invoice):  # noqa: F811
    pending = Pending.objects.filter(changes__cash_id=cash.pk).order_by('pk').first()
    run_command(admin, 'unapply', 'invoice', invoice.pk, {'application': pending.pk, 'reason': 'wrong invoice'})
    cash.refresh_from_db()


def test_a_planned_applied_cash_is_released_and_posted(admin, applied):  # noqa: F811
    cash, invoice = applied('planned')
    out = _post(admin, 'cash', cash)
    assert out['created'] and cash.dt_journaled and cash.status == 'released'
    invoice.refresh_from_db()
    assert float(invoice.totals['balance']) == 0


@pytest.mark.parametrize('unapplied', [False, True])
@pytest.mark.parametrize('status', HOLDS)
def test_a_held_cash_is_let_go_and_posts(admin, applied, status, unapplied):  # noqa: F811
    cash, invoice = applied(status)
    if unapplied:
        _unapply(admin, cash, invoice)
    assert _refused(admin, 'cash', cash).code == 'journal_held'
    _set(admin, cash, status='released')
    assert _post(admin, 'cash', cash)['created'] and cash.dt_journaled


@pytest.mark.parametrize('was,to', [('planned', 'complete'), ('planned', 'void'), ('no-journal', 'canceled'),
                                    ('signoff-request', 'refunded'), ('no-journal', ''), ('released', 'planned'),
                                    ('released', 'no-journal'), ('complete', 'released'), ('on-hold', 'released')])
def test_no_other_move_of_an_applied_cash_is_opened(admin, applied, was, to):  # noqa: F811
    cash, _ = applied(was)
    with pytest.raises(Refused) as refused:
        _set(admin, cash, status=to)
    assert (refused.value.status, refused.value.code) == (409, 'cash_settled')
    cash.refresh_from_db()
    assert cash.status == was


def test_the_way_out_carries_no_other_change(admin, applied):  # noqa: F811
    cash, _ = applied('no-journal')
    with pytest.raises(Refused) as refused:
        _set(admin, cash, status='released', amount=60)
    assert refused.value.code == 'cash_settled' and refused.value.details['fields'] == ['amount']
    cash.refresh_from_db()
    assert (cash.status, float(cash.amount)) == ('no-journal', 100)
