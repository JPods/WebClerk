"""A rep makes no invoice from an order; an agent does (Q669: "agent yes if that is an
instruction from the users, rep no").

order~to_invoice and order~ship make an invoice, and said so nowhere the door could check: a rep,
who may not change invoices (Q624), made one by converting or shipping an order. A command now
declares the records it makes (register_command makes=) and the door asks the caller's create
right on each before the command runs. No role is named in code: the shipped lists give a rep
the create right on invoice today, and ``rep_creates_no_invoice`` sets the line that takes it away.
"""
import pytest

from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, OrderLine, Quote, QuoteLine
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def rep_creates_no_invoice(shipped_access):
    """The role data Q669 needs: Setting wc:model invoice, config.access.roles.rep.create = false."""
    from apps.core.models import Setting
    from apps.core.services import access
    setting = Setting.objects.get(purpose='wc:model', parent_model='invoice')
    setting.config['access']['roles']['rep']['create'] = False
    setting.save()
    access.clear_cache()
    return OrgBase.objects.create(company='Invoice Buyer', org_type='customer', is_active=True, security_level=1)


def _document(header, line, buyer):
    doc = header.objects.create(customer_id=buyer.pk, rep_id=buyer.rep_id, security_level=1, status='released',
                                terms='N30', finance={'sales_tax_rate': 0})
    fk = 'order' if header is Order else 'quote'
    row = line.objects.create(**{fk: doc}, line_number=1, quantity={'active': 2, 'remaining': 2},
                              price={'unit': 50.0, 'precision': 2})
    return doc, row


@pytest.mark.parametrize('model_key,verb', [('order', 'to_invoice'), ('order', 'ship'), ('quote', 'to_invoice')])
def test_a_rep_is_refused_every_command_that_makes_an_invoice(rep_creates_no_invoice, model_key, verb):
    buyer = rep_creates_no_invoice
    _rep, rep = rep_of(buyer)
    doc, _line = _document(*((Order, OrderLine) if model_key == 'order' else (Quote, QuoteLine)), buyer)

    response = run(rep, model_key, doc.pk, verb)

    assert response.status_code == 403, response.content
    body = response.json()
    assert body['error']['code'] == 'create_not_permitted' and body['error']['details']['makes'] == ['invoice']
    assert 'makes an invoice, which your role may not create' in body['message']      # says why, and who to ask
    assert not Invoice.objects.exists()


@pytest.mark.parametrize('verb', ['to_invoice', 'ship'])
def test_on_the_shipped_role_data_a_rep_is_refused_the_invoice(shipped_access, verb):
    """The shipped lists now carry the line themselves (w10, core 0109): nothing is set by hand here."""
    assert shipped_access['invoice']['roles']['rep']['create'] is False
    buyer = OrgBase.objects.create(company='Shipped Lists Buyer', org_type='customer', is_active=True, security_level=1)
    _rep, rep = rep_of(buyer)
    order, _line = _document(Order, OrderLine, buyer)

    response = run(rep, 'order', order.pk, verb)

    assert response.status_code == 403, response.content
    body = response.json()
    assert body['error']['code'] == 'create_not_permitted' and body['error']['details']['makes'] == ['invoice']
    assert not Invoice.objects.exists()


def test_a_rep_still_makes_an_order_from_a_quote(rep_creates_no_invoice):
    buyer = rep_creates_no_invoice
    _rep, rep = rep_of(buyer)
    quote, _line = _document(Quote, QuoteLine, buyer)

    made = result(run(rep, 'quote', quote.pk, 'to_order'))

    assert Order.objects.filter(pk=made['order_id']).exists()


def test_an_agent_makes_the_invoice_and_the_records_say_who_did(rep_creates_no_invoice):
    buyer = rep_creates_no_invoice
    agent, client = login('agent')
    order, _line = _document(Order, OrderLine, buyer)

    made = result(run(client, 'order', order.pk, 'to_invoice'))

    invoice = Invoice.objects.get(pk=made['invoice_id'])
    assert invoice.lines.count() == 1
    # Who made it is on record in three places; the invoice's own comments.process is not one
    # of them (it is empty), which the w11 report says.
    assert invoice.metadata['history']['created']['contact_id'] == agent.pk
    order.refresh_from_db()
    assert [(c['mgs'], c['user_id']) for c in order.comments['process']] == [('order~to_invoice', agent.pk)]
    from apps.core.models.log import Log
    assert Log.objects.filter(purpose='audit', model_name__iexact='invoice', record_id=invoice.pk, user_id=agent.pk).exists()
    assert not (invoice.comments or {}).get('process')


def test_an_agent_ships(rep_creates_no_invoice):
    buyer = rep_creates_no_invoice
    _agent, client = login('agent')
    order, line = _document(Order, OrderLine, buyer)
    result(run(client, 'order', order.pk, 'pack', {'packed_lines': [{'line_id': line.pk, 'qty_packed': 2}]}))

    shipped = result(run(client, 'order', order.pk, 'ship', {'shipping_data': {'carrier': 'UPS'}}))

    assert Invoice.objects.filter(pk=shipped['invoice_id']).exists() and shipped['lines_shipped'] == 1
