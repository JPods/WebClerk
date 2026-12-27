"""Stored text prints as text, never as markup (S2-104, L8b-043; 2026-12-25).

Every value a report page takes from a record passes render_report._safe. The marker is a harmless
bold tag: it must arrive escaped in every layout, from every text field. And the PDF engine opens
no address a page names, a local file or another server.
"""
from types import SimpleNamespace

import pytest

from apps.core.services import render_report as rr
from apps.core.views import parade_preview_view as pp

MARK = '<b>marker</b> & "quoted"'
SHOWN = '&lt;b&gt;marker&lt;/b&gt; &amp; &quot;quoted&quot;'


class Marked(dict):
    """A record whose every text field holds the marker, the ones a layout asks for later included."""
    numbers = ('total', 'balance', 'amount', 'cost', 'tax', 'qty', 'qty_shipped', 'qty_to_pick',
               'extended_cost', 'commission')

    def get(self, key, default=None):
        if key in self:
            return self[key]
        return 5 if key in self.numbers else MARK

    __missing__ = get


def _data():
    party = {'links': {'contact': {'name': MARK}}}
    row = Marked(refs=party, finance={'commission': 1}, dt_created=1)
    signed = SimpleNamespace(question=MARK, dt_completed=1, parent_model=MARK, parent_id=1, round=1,
                             answered_by={'email': MARK}, config={'signoff': {
        'by': MARK, 'by_agent': True, 'for_name': MARK, 'note': MARK, 'sha256': MARK, 'answered': 1, 'open': 0,
        'entries': [{'question': MARK, 'answer': MARK, 'answered_by': {'email': MARK}, 'dt_completed': 1}]}})
    return Marked(record=signed, lines=[Marked()], records=[row], invoices=[row], cash_entries=[row], refs=party,
                  totals={}, filters={'rep_name': MARK, 'period_start': MARK, 'period_end': MARK}, model=None)


def _company():
    return {k: MARK for k in ('name', 'address', 'phone', 'email', 'website')}


@pytest.mark.django_db
@pytest.mark.parametrize('template', sorted({f.__name__: k for k, f in rr._TEMPLATE_MAP.items()}.values()))
def test_every_layout_prints_record_text_as_text(template):
    html = rr._TEMPLATE_MAP[template](_data(), _company())
    assert SHOWN in html and '<b>marker' not in html


@pytest.mark.django_db
def test_the_generic_layout_prints_record_text_as_text():
    with_lines, a_list = _data(), _data()
    a_list['lines'] = []
    for data in (with_lines, a_list):
        html = rr._template_generic(data, _company(), MARK)
        assert SHOWN in html and '<b>marker' not in html


@pytest.mark.parametrize('value', [rr._money, rr._qty, rr._date_str, rr._safe])
def test_a_value_that_is_not_what_the_formatter_expects_is_still_text(value):
    assert value(MARK) == SHOWN
    assert rr._safe(value(MARK)) == SHOWN            # escaped once, however often it is asked


def test_plain_report_content_is_text_and_html_content_is_the_authors():
    def page(kind):
        return rr._render_content_report(MARK, kind, _company(), 'R', {})
    assert '<b>marker' not in page('plain') and SHOWN in page('plain')
    assert '<b>marker' in page('html')


def test_an_address_keeps_its_line_ends():
    assert rr._safe_lines('1 Main <St>\nTown') == '1 Main &lt;St&gt;<br>Town'


def test_the_pdf_engine_opens_no_file_and_no_address(monkeypatch):
    import weasyprint
    given = {}

    class Page:
        def __init__(self, **kw):
            given.update(kw)

        def render(self):
            return self
    monkeypatch.setattr(weasyprint, 'HTML', Page)
    rr.pdf_document('<p>x</p>')
    fetch = given['url_fetcher'].fetch
    for address in ('file:///nowhere/marker.txt', 'http://marker.invalid/', 'https://marker.invalid/',
                    'ftp://marker.invalid/'):
        with pytest.raises(ValueError, match='disallowed protocol'):
            fetch(address)
    assert fetch('data:text/plain,ok').read() == b'ok'


def test_a_page_still_becomes_a_pdf():
    document = rr.pdf_document(f'<p>{rr._safe(MARK)}</p>')
    assert len(document.pages) == 1 and document.write_pdf().startswith(b'%PDF-')


def test_the_parade_preview_prints_stored_text_as_text():
    field = {'field': 'attention', 'label': MARK}
    section = {'columns': [{**field, 'title': MARK, 'fields': [field]}], 'fields': [field], 'rows': [field],
               'group_by': 'attention', 'group_label': MARK, 'label': MARK, 'source': 'attention',
               'left_text': MARK, 'preamble': MARK, 'blocks': [{'label': MARK, 'lines': [MARK]}]}
    kinds = ('address_blocks', 'meta_row', 'line_items', 'detail_fields', 'data_table', 'comments', 'totals',
             'conditions', 'signature', 'footer')
    sample = {'attention': MARK, 'lines': [{'attention': MARK}]}
    report = SimpleNamespace(name=MARK, target_model=MARK, category=MARK)
    for kind in kinds:
        html = pp._render_sample_html(MARK, 'order', dict(sample), {'sections': [{**section, 'type': kind}]})
        assert SHOWN in html and '<b>marker' not in html, kind
    letter = {'subject': 'Hi {{attention}}', 'body': f'{MARK} {{{{attention}}}}', 'channel': MARK}
    for html in (pp._render_letter_html(report, letter, sample), pp._render_raw_html(report, {'template': MARK}, sample),
                 pp._render_no_layout_html(report, {'template': MARK}, sample),
                 pp._render_no_layout_html(report, {'action': MARK}, sample)):
        assert '<b>marker' not in html and '&lt;b&gt;marker' in html
