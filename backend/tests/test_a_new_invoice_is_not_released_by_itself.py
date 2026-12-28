"""A new invoice saved with its lines keeps the status it was made with: its total was worked out before the lines
were saved, 0.00 counted as paid, and the lines then moved it from paid to released."""
import pytest

from apps.accounts.models import Term
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.transactions.models import Invoice, Receipt
from apps.transactions.services.pricing.totals_compute import recalculate_totals

pytestmark = pytest.mark.django_db

LINE = {'item': {'description': 'Work'}, 'quantity': {'active': 1}, 'price': {'unit': 100}}


@pytest.fixture
def buyer():
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    return Customer.objects.create(company='Ann')


@pytest.mark.parametrize('rate', [0, 8])
@pytest.mark.parametrize('opened_first', [False, True])
def test_customer_and_lines_together_leave_the_status_alone(buyer, rate, opened_first):
    data = {'customer': buyer.pk, 'terms': 'N30', 'status': 'planned', 'finance': {'sales_tax_rate': rate}, 'lines': [LINE]}
    if opened_first:
        data['id'] = save_record(Actor.system(), {}, model_key='invoice').obj.pk
    made = save_record(Actor.system(), data, model_key='invoice').obj
    made.refresh_from_db()
    assert made.lines.count() == 1 and made.totals['total'] >= 100
    assert made.status == 'planned'


@pytest.mark.parametrize('model', [Invoice, Receipt])
def test_nothing_owed_is_not_paid(model):
    doc = model.objects.create(status='planned')
    recalculate_totals(doc.pk, model._meta.model_name)
    doc.refresh_from_db()
    assert (doc.status, doc.totals['cash_state']) == ('planned', 'paid')
