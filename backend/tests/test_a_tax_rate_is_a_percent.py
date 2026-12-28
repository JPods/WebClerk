"""Stored rates are converted once, and no document's money moves (L2p-006, Q556)."""
import importlib
from io import StringIO

import pytest
from django.apps import apps
from django.core.management import call_command

from apps.accounts.models import GlAccount, GlJournal, TaxJurisdiction
from apps.core.models.pending import Pending
from apps.transactions.models import Invoice, Quote, QuoteLine
from apps.transactions.services.pricing.totals_compute import recalculate_totals

pytestmark = pytest.mark.django_db
to_percents = importlib.import_module('apps.transactions.migrations.0084_a_tax_rate_is_a_percent').to_percents


def _stored_as_before(rate, stored, line_tax=None, line_stored=None):
    """A quote of 100.00 taxed at ``rate`` percent, then its rates stored as the release before did."""
    quote = Quote.objects.create(finance={'sales_tax_rate': rate})
    QuoteLine.objects.create(quote=quote, line_number=1, quantity={'active': 1}, tax=line_tax or {},
                             price={'unit': 100.0, 'precision': 2})
    quote.refresh_from_db()
    line = quote.lines.get()
    fraction = line.totals['tax_rate'] / 100
    Quote.objects.filter(pk=quote.pk).update(
        finance={**quote.finance, 'sales_tax_rate': stored},
        metadata={**quote.metadata, 'tax_decisions': {**quote.metadata['tax_decisions'], 'header_rate': rate / 100,
                  'lines': [{**d, 'rate': d['rate'] / 100} for d in quote.metadata['tax_decisions']['lines']]}})
    QuoteLine.objects.filter(pk=line.pk).update(totals={**line.totals, 'tax_rate': fraction},
                                                tax={**line.tax, **(line_stored or {})})
    return quote, line


def _rates(quote):
    quote.refresh_from_db()
    line, trail = quote.lines.get(), quote.metadata['tax_decisions']
    return quote.finance['sales_tax_rate'], line.totals['tax_rate'], trail['header_rate'], trail['lines'][0]['rate']


def test_a_fraction_becomes_the_percent_it_was_charged_as_once(capsys):
    fraction, _ = _stored_as_before(7.25, 0.0725)
    percent, _ = _stored_as_before(8.25, 8.25)
    typed, line = _stored_as_before(0, 0, {'sales_rate': 2, 'rate_source': 'line'}, {'sales_rate': 0.02})
    place = TaxJurisdiction.objects.create(tax_jurisdiction='Fractionville', tax_rate_sales=0.0475, tax_rate_cost=0,
                                           tax_rate_on_shipping=6.5)
    money = {q.pk: q.totals for q in Quote.objects.all()}
    to_percents(apps, None)
    assert 'tax jurisdictions' in capsys.readouterr().out
    assert _rates(fraction) == (7.25,) * 4 and _rates(percent) == (8.25,) * 4
    assert _rates(typed) == (0, 2.0, 0, 2.0) and typed.lines.get().tax['sales_rate'] == 2.0
    place.refresh_from_db()
    assert (place.tax_rate_sales, place.tax_rate_cost, place.tax_rate_on_shipping) == (4.75, 0, 6.5)
    assert fraction.metadata['tax_rate_was']['finance.sales_tax_rate'] == 0.0725

    for quote in (fraction, percent, typed):
        assert quote.totals == money[quote.pk], 'the conversion moves no money'
        recalculate_totals(quote.pk, 'quote')
        quote.refresh_from_db()
        assert quote.totals['tax'] == money[quote.pk]['tax'], 'nor does the next save'

    # Half a percent, typed later on a converted record, is left alone by a second run.
    TaxJurisdiction.objects.filter(pk=place.pk).update(tax_rate_sales=0.5)
    to_percents(apps, None)
    place.refresh_from_db()
    assert place.tax_rate_sales == 0.5 and _rates(fraction) == (7.25,) * 4


def test_a_rate_of_one_is_kept_as_it_was_charged_and_named(capsys):
    quote, _ = _stored_as_before(100, 1)
    Quote.objects.filter(pk=quote.pk).update(ida='CHECK-ME')
    to_percents(apps, None)
    assert _rates(quote)[0] == 100.0 and 'quote CHECK-ME' in capsys.readouterr().out
    assert 'quote CHECK-ME: 100%, tax 100.00' in _report()


def _report():
    out = StringIO()
    call_command('report_money_to_check', stdout=out)
    return out.getvalue()


def test_the_report_names_commission_and_cash_to_check(chart_of_accounts):
    assert _report().count(': 0\n') >= 3
    invoice = Invoice.objects.create(ida='TWICE-inv', commission={'total': 10.0, 'accrued': True})
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1)
    account = GlAccount.objects.first().ida
    for source, pk in (('invoice_commission', invoice.pk), ('invoice_commission', invoice.pk), ('order_commission', 987654)):
        GlJournal.objects.create(ida='CM', account=account, debit=10, credit=0, type='CM', source_model=source, source_id=pk)
    first = Pending.objects.create(model_name='cash', record_id='1', purpose='cash-application',
                                   changes={'reverses': 5, 'amount': -10, 'cash_id': 1})
    second = Pending.objects.create(model_name='cash', record_id='1', purpose='cash-application',
                                    changes={'reverses': first.pk, 'amount': 10, 'cash_id': 1})
    before = GlJournal.objects.count()
    told = _report()
    assert 'invoice TWICE-inv (journalized): 20.00 in the GL, 10.00 expected' in told
    assert 'order 987654: 10.00' in told and f'pending {second.pk} reverses pending {first.pk}' in told
    assert GlJournal.objects.count() == before


def test_a_form_opened_before_the_release_does_not_save_the_fraction_back(capsys):
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    quote, _ = _stored_as_before(7.25, 0.0725)
    typed, line = _stored_as_before(0, 0, {'sales_rate': 2, 'rate_source': 'line'}, {'sales_rate': 0.02})
    place = TaxJurisdiction.objects.create(tax_jurisdiction='Fractionville', tax_rate_sales=0.0475)
    held = {}
    for doc in (quote, typed, place):
        doc.refresh_from_db()
        held[doc] = doc.version
    to_percents(apps, None)
    for doc, data in ((quote, {'finance': quote.finance}), (typed, {'lines': [{'id': line.pk, 'tax': {'sales_rate': 0.02}}]}),
                      (place, {'tax_rate_sales': 0.0475})):
        with pytest.raises(Refused) as refused:
            save_record(Actor.system(), {'id': doc.pk, 'version': held[doc], **data}, model_key=doc._meta.model_name.replace('taxj', 'tax_j'))
        assert refused.value.code == 'version_conflict'
    assert _rates(quote) == (7.25,) * 4
