"""<document>~recalc tells a caller only the totals their role reads (Q571, Q628; review change 4).

The answer carried margin and margin_pc under its own words, so a rep and an agent, whose read of
the same document holds no margin, were told it by the command: with the price known, margin is
our cost.
"""
import pytest

from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine, Quote, QuoteLine
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db

DOCUMENTS = {'quote': (Quote, QuoteLine), 'order': (Order, OrderLine), 'invoice': (Invoice, InvoiceLine)}


@pytest.fixture
def buyer(shipped_access):
    return OrgBase.objects.create(company='Margin Buyer', org_type='customer', is_active=True, security_level=1)


def _document(model_key, buyer):
    header, line = DOCUMENTS[model_key]
    doc = header.objects.create(customer_id=buyer.pk, rep_id=buyer.rep_id, finance={'sales_tax_rate': 0},
                                security_level=1)
    line.objects.create(**{model_key: doc}, quantity={'active': 2},
                        price={'unit': 50.0, 'precision': 2}, cost={'unit': 30.0})
    return doc


@pytest.mark.parametrize('model_key', DOCUMENTS)
@pytest.mark.parametrize('role', ['rep', 'agent'])
def test_recalc_tells_a_rep_and_an_agent_the_total_and_not_the_margin(buyer, role, model_key):
    _person, client = rep_of(buyer) if role == 'rep' else login('agent')
    doc = _document(model_key, buyer)

    answer = result(run(client, model_key, doc.pk, 'recalc'))

    assert answer['total'] == 100.0 and answer['lines_recalculated'] == 1
    assert 'margin' not in answer and 'margin_pc' not in answer
    assert '40' not in {str(v).split('.')[0] for v in answer.values()}      # nor under another name
    doc.refresh_from_db()
    assert doc.totals['margin'] == 40.0                                     # it was worked out and kept


@pytest.mark.parametrize('model_key', DOCUMENTS)
def test_recalc_still_tells_sales_the_margin(buyer, model_key):
    doc = _document(model_key, buyer)

    answer = result(run(login('sales')[1], model_key, doc.pk, 'recalc'))

    assert (answer['total'], answer['margin'], answer['margin_pc']) == (100.0, 40.0, 40.0)


def test_a_lines_recalc_tells_an_agent_the_documents_total_and_not_its_margin(buyer):
    doc = _document('order', buyer)
    line = doc.lines.get()

    answer = result(run(login('agent')[1], 'order_line', line.pk, 'recalc'))

    assert answer['line'] == {'line_id': line.pk, 'quantity': 2.0}
    assert answer['totals']['total'] == 100.0 and answer['totals']['balance'] is not None
    assert 'margin' not in answer['totals'] and 'margin_pc' not in answer['totals']
