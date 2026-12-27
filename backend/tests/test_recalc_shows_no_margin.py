"""<document>~recalc tells a caller only the totals their role reads (review change 4).

The answer carried margin and margin_pc under its own words, so a role whose read of the same
document holds no margin was told it by the command: with the price known, margin is our cost.

The shipped lists give an agent (Q670) and a rep (Q741) the staff view of cost and margin, so on
those lists each is told what sales is told; the door reads the lists, not the role's name, and a
company's own list without them holds the rule. A rep recalculates no invoice (Q624).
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


def _without_figures(role, model_key):
    """A company that points this role's lists at a set of its own without cost, margin or commission."""
    from apps.core.models import Setting
    from apps.core.services import access
    setting = Setting.objects.get(purpose='wc:model', parent_model=model_key)
    acc = setting.config['access']
    acc['sets']['our_view'] = [p for p in acc['sets']['all'] if access.figure_kind(p) not in ('cost', 'margin', 'commission')]
    for mode in ('view', 'edit'):                                # what is edited must be viewed
        acc['roles'][role][mode] = ['@our_view']
    setting.save()
    access.clear_cache()


@pytest.mark.parametrize('model_key', ['quote', 'order'])
def test_recalc_tells_a_rep_whose_list_leaves_it_out_the_total_and_not_the_margin(buyer, model_key):
    _person, client = rep_of(buyer)
    _without_figures('rep', model_key)
    doc = _document(model_key, buyer)

    answer = result(run(client, model_key, doc.pk, 'recalc'))

    assert answer['total'] == 100.0 and answer['lines_recalculated'] == 1
    assert 'margin' not in answer and 'margin_pc' not in answer
    assert '40' not in {str(v).split('.')[0] for v in answer.values()}      # nor under another name
    doc.refresh_from_db()
    assert doc.totals['margin'] == 40.0                                     # it was worked out and kept


@pytest.mark.parametrize('role, model_key', [(r, m) for r in ('sales', 'agent', 'rep') for m in DOCUMENTS
                                             if (r, m) != ('rep', 'invoice')])
def test_recalc_tells_sales_the_margin_and_an_agent_and_a_rep_as_staff(buyer, role, model_key):
    client = rep_of(buyer)[1] if role == 'rep' else login(role)[1]
    buyer.refresh_from_db()
    doc = _document(model_key, buyer)

    answer = result(run(client, model_key, doc.pk, 'recalc'))

    assert (answer['total'], answer['margin'], answer['margin_pc']) == (100.0, 40.0, 40.0)


def test_a_lines_recalc_tells_a_login_the_documents_total_and_not_a_margin_its_list_leaves_out(buyer):
    """The line's command, held to the order's list."""
    _without_figures('agent', 'order')
    doc = _document('order', buyer)
    line = doc.lines.get()

    answer = result(run(login('agent')[1], 'order_line', line.pk, 'recalc'))

    assert answer['line'] == {'line_id': line.pk, 'quantity': 2.0}
    assert answer['totals']['total'] == 100.0 and answer['totals']['balance'] is not None
    assert 'margin' not in answer['totals'] and 'margin_pc' not in answer['totals']


def test_a_lines_recalc_tells_an_agent_the_margin_as_staff(buyer):
    doc = _document('order', buyer)
    line = doc.lines.get()

    answer = result(run(login('agent')[1], 'order_line', line.pk, 'recalc'))

    assert answer['totals']['total'] == 100.0 and answer['totals']['margin'] == 40.0
