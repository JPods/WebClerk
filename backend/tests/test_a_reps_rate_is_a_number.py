"""A rep's commission rate is a number, and a rate of nothing is nothing however it was stored (browser pass m29,
defect 37).

The rate's box on the rep's page is a text box, and a save keeps a leaf of ``financial`` as it is sent: a rate typed
back to 0 was stored as the text "0". Populate Commission compared it with the number 0, took it for a rate, and
answered "Commission on …: <rep> 0.00" with the rep written on the lines at 0, where the number 0 answers "No
commission was set …". The save now stores the number, and the one reader of the stored rate reads a number."""
import pytest

from apps.orgs.models import OrgBase
from apps.transactions.models import Order, OrderLine
from apps.transactions.services.pricing.commission_compute import as_rate, get_rep_commission_config
from tests.command_roles import login, result, run, shipped_access  # noqa: F401  (a fixture)

pytestmark = pytest.mark.django_db

RATE = 'financial.rep.commissions.rate_pct'


def _rep(rate=0):
    return OrgBase.objects.create(security_level=1, company='Prairie', org_type='rep', is_active=True,
                                  financial={'rep': {'commissions': {'rate_pct': rate}}})


def _order(rep):
    buyer = OrgBase.objects.create(security_level=1, company='Harbor', org_type='customer', is_active=True)
    doc = Order.objects.create(security_level=1, customer_id=buyer.pk, terms='N30', finance={'sales_tax_rate': 0},
                               rep_id=rep.pk)
    OrderLine.objects.create(order=doc, quantity={'active': 1}, price={'unit': 100})
    return doc


def _type(client, rep, value, key=RATE):
    rep.refresh_from_db()
    body = {key: value} if key == RATE else {'financial': {'rep': {'commissions': {'rate_pct': value}}}}
    answer = client.put(f'/wcapi/rep/{rep.pk}/', {'version': rep.version, **body}, format='json')
    rep.refresh_from_db()
    return answer


def _stored(rep):
    return rep.financial['rep']['commissions']['rate_pct']


@pytest.mark.parametrize('typed, kept', [('0', 0), ('10', 10), (' 7.5 ', 7.5), ('', 0), (12, 12), (2.25, 2.25)])
def test_a_rate_typed_on_the_reps_page_is_stored_as_a_number(shipped_access, typed, kept):  # noqa: F811
    rep = _rep(5)
    answer = _type(login('admin')[1], rep, typed)
    assert answer.status_code == 200, answer.content
    assert _stored(rep) == kept and type(_stored(rep)) is type(kept)


def test_the_whole_financial_sent_at_once_is_stored_the_same(shipped_access):  # noqa: F811
    rep = _rep(5)
    assert _type(login('admin')[1], rep, '0', key='whole').status_code == 200
    assert _stored(rep) == 0 and type(_stored(rep)) is int


def test_words_for_a_rate_are_refused_and_say_what_a_rate_is(shipped_access):  # noqa: F811
    rep = _rep(5)
    answer = _type(login('admin')[1], rep, 'ten percent')
    assert answer.status_code == 400 and answer.json()['error']['code'] == 'rate_not_a_number', answer.content
    assert 'is a number of percent, such as 10 for 10%' in answer.json()['message']
    assert _stored(rep) == 5


def test_a_save_that_does_not_touch_the_money_leaves_it_alone(shipped_access):  # noqa: F811
    """No broad coercion: another leaf of financial sent as text is kept as it was sent, as before."""
    rep = _rep(5)
    answer = login('admin')[1].put(f'/wcapi/rep/{rep.pk}/', {'version': rep.version, 'company': 'Prairie Holdings'},
                                   format='json')
    assert answer.status_code == 200, answer.content
    rep.refresh_from_db()
    assert _stored(rep) == 5


def test_typed_back_to_0_populate_commission_sets_nothing_and_says_where_the_rate_is(shipped_access):  # noqa: F811
    """The walk's steps: the rate typed as 10, then typed back to 0, then Workflow, Populate Commission."""
    rep = _rep(0)
    admin = login('admin')[1]
    assert _type(admin, rep, '10').status_code == 200
    assert _type(admin, rep, '0').status_code == 200
    order = _order(rep)
    answer = result(run(login('accounting')[1], 'order', order.pk, 'populate_commission'))
    order.refresh_from_db()
    assert answer['populated'] is False
    assert answer['messages'][0].startswith(f'No commission was set on order {order.ida or order.pk}: the commission '
                                            f'rate of Prairie is 0')
    assert not (order.lines.get().commission or {}).get('reps')


@pytest.mark.parametrize('held', ['0', '0.0', ' 0 ', '', None, 0, 0.0])
def test_a_zero_rate_already_stored_as_text_is_read_as_zero(shipped_access, held):  # noqa: F811
    """A database that kept "0" from before this change: the same answer as for the number 0, and no rep on the lines."""
    rep = _rep(held)
    order = _order(rep)
    answer = result(run(login('accounting')[1], 'order', order.pk, 'populate_commission'))
    order.refresh_from_db()
    assert answer['populated'] is False and 'the commission rate of Prairie is 0' in answer['messages'][0]
    assert not (order.lines.get().commission or {}).get('reps')


def test_a_rate_already_stored_as_text_pays_as_the_number_and_the_line_carries_a_number(shipped_access):  # noqa: F811
    rep = _rep('10')
    order = _order(rep)
    answer = result(run(login('accounting')[1], 'order', order.pk, 'populate_commission'))
    order.refresh_from_db()
    entry = order.lines.get().commission['reps'][0]
    assert (entry['rate_pct'], entry['amount']) == (10, 10.0) and type(entry['rate_pct']) is int
    assert answer['messages'] == [f'Commission on order {order.ida or order.pk}: Prairie 10.00']


def test_the_one_reader_of_the_stored_rate_gives_a_number():
    assert get_rep_commission_config(_rep('12.5').pk)['rate_pct'] == 12.5
    assert get_rep_commission_config(_rep('junk').pk)['rate_pct'] == 0
    assert [as_rate(v) for v in ('0', '10', '2.50', '', None, 'x', True, 'nan')] == [0, 10, 2.5, 0, 0, None, None, None]
