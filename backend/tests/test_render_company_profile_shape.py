"""The report renderer reads the company profile as it is stored (found 2026-11-29: the invoice
PDF crashed on wc_demo).

_get_company_info took the first Setting named like "company" and used its whole config, where
top-level email is the SMTP block (a dict); the company itself is config.company, with a
structured address. _render_header joined them as strings: TypeError. Every template that
shares the header, and the two that print the company's address, failed or printed a dict.
"""
import pytest

pytestmark = pytest.mark.django_db

STORED = {
    'email': {'provider': 'smtp', 'smtp_port': 587, 'from_email': ''},
    'company': {
        'name': 'Demo Works LLC', 'email': 'hello@demo.example', 'phone': '555.0100',
        'website': 'demo.example', 'tax_id': '00-0000000',
        'address': {'zip': '00000', 'city': 'Springfield', 'state': 'ST', 'country': 'US',
                    'street1': '1 Demo Way', 'street2': ''},
        'address_full': '1 Demo Way, Springfield, ST 00000',
    },
}


@pytest.fixture
def profile():
    from apps.core.models import Setting
    setting, _ = Setting.objects.get_or_create(purpose='wc:company_profile',
                                               defaults={'name': 'Company Profile', 'config': {}})
    setting.name, setting.config, setting.is_active = 'Company Profile', {**(setting.config or {}), **STORED}, True
    setting.save()
    return setting


def test_company_info_is_the_profiles_company_as_text(profile):
    from apps.core.services.render_report import _get_company_info
    info = _get_company_info()
    assert info['name'] == 'Demo Works LLC'
    assert info['address'] == '1 Demo Way, Springfield, ST 00000'
    assert (info['phone'], info['email']) == ('555.0100', 'hello@demo.example')
    assert all(isinstance(v, str) for v in info.values())


def test_a_structured_address_without_address_full_becomes_one_line(profile):
    from apps.core.services.render_report import _address_text
    assert _address_text({'street1': '2 Elm', 'street2': 'Suite 4', 'city': 'Townville', 'state': 'ST',
                          'zip': '11111'}) == '2 Elm, Suite 4, Townville, ST 11111'
    assert _address_text('already text') == 'already text'
    assert _address_text(None) == ''


@pytest.mark.parametrize('template', ['invoice', 'order_confirmation', 'purchase_order', 'packing_slip',
                                      'customs_proforma', 'statement', 'pick_list'])
def test_every_template_renders_with_the_stored_profile(profile, template):
    from apps.core.services import render_report as rr
    html = rr._TEMPLATE_MAP[template]({'ida': 'X-1', 'lines': [], 'records': [], 'totals': {}}, rr._get_company_info())
    assert 'Demo Works LLC' in html
    assert "{'zip'" not in html and "'street1'" not in html


def test_company_text_is_escaped(profile):
    from apps.core.services import render_report as rr
    profile.config = {**profile.config, 'company': {**STORED['company'], 'name': '<b>Bold</b> Co'}}
    profile.save()
    html = rr._render_header(rr._get_company_info(), 'Invoice')
    assert '<b>Bold</b>' not in html and '&lt;b&gt;Bold&lt;/b&gt;' in html
