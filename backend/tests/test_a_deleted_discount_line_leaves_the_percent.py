"""Deleting the record line of an old dollar discount takes off its own dollars only (L2p-009)."""
import pytest

from apps.transactions.models import Quote, QuoteLine
from apps.transactions.services.pricing.document_discount import apply_document_discount

pytestmark = pytest.mark.django_db


def _quote_with_a_ten_dollar_line():
    quote = Quote.objects.create(finance={'sales_tax_rate': 0})
    QuoteLine.objects.create(quote=quote, quantity={'active': 1}, cost={'unit': 0},
                             price={'unit': 200.0, 'precision': 2})
    record = QuoteLine.objects.create(quote=quote, line_type='discount', quantity={'active': 1},
                                      price={'unit': 10.0, 'precision': 2}, cost={'unit': 0})
    quote.refresh_from_db()
    assert quote.totals['amount'] == 190.0
    return quote, record


def test_a_later_percent_discount_stays():
    quote, record = _quote_with_a_ten_dollar_line()
    apply_document_discount(quote, percent=10)
    record.delete()
    quote.refresh_from_db()
    assert quote.allocations['discount_percent'] == 10.0
    assert quote.totals['amount'] == 180.0


@pytest.mark.parametrize('dollars, left', [(10.0, None), (15.0, 5.0)])
def test_a_percent_typed_beside_the_dollars_stays(dollars, left):
    quote, record = _quote_with_a_ten_dollar_line()
    quote.allocations = {**quote.allocations, 'discount_amount': dollars, 'discount_percent': 10}
    quote.save()
    record.delete()
    quote.refresh_from_db()
    assert quote.allocations.get('discount_amount') == left
    assert quote.totals['amount'] == 180.0


def test_the_lines_own_dollars_still_come_off():
    quote, record = _quote_with_a_ten_dollar_line()
    record.delete()
    quote.refresh_from_db()
    assert 'discount_amount' not in quote.allocations and quote.totals['amount'] == 200.0
