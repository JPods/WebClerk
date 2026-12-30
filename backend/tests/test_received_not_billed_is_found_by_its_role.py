"""The balance check finds received-not-billed by the account's role, which a receipt posts by, and not by an account
number that starts 2050 (Bill, Q878: "yes"). A company that renumbered its accounts gets the same answer."""
import pytest

from apps.accounts.models import GlAccount
from apps.core.models import Setting
from apps.core.services.balance_checker import check_gl_inventory
from tests.test_receipt_journal import _received_receipt, _run

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _renumber(role, code):
    """The company gives the role an account of its own number."""
    company = Setting.objects.get(purpose='wc:company_profile')
    old = GlAccount.objects.get(ida=company.config['gl_defaults'][role])
    GlAccount.objects.create(ida=code, name=old.name, type=old.type, category=old.category, used_for=old.used_for)
    company.config = {**company.config, 'gl_defaults': {**company.config['gl_defaults'], role: code}}
    company.save()


def test_the_standard_chart_reports_what_stands_in_received_not_billed():
    _, receipt = _received_receipt(qty=10, freight=5)
    _run('journalize', 'receipt', receipt.pk)
    findings, checked = check_gl_inventory()
    assert not findings and checked['received_not_billed'] == -5.0
    assert checked['received_not_billed_account'] == '2050-received_not_billed'


def test_a_renumbered_chart_gets_the_same_answer():
    _renumber('received_not_billed', '2310-goods_in_no_bill')
    _, receipt = _received_receipt(qty=10, freight=5)
    _run('journalize', 'receipt', receipt.pk)
    findings, checked = check_gl_inventory()
    assert not findings, findings
    assert checked['gl_inventory'] == 45.0
    assert checked['received_not_billed'] == -5.0, 'the freight someone else bills stands in the account of the role'
    assert checked['received_not_billed_account'] == '2310-goods_in_no_bill'


def test_an_account_numbered_2050_that_has_another_role_is_not_counted():
    """The company moved received-not-billed and uses a 2050 number for something else."""
    _renumber('received_not_billed', '2310-goods_in_no_bill')
    from apps.accounts.services.gl_posting import post
    post([dict(ida='zz-2050', account='2050-received_not_billed', source='manual', type='general', source_id=1, source_model='manual', debit=30),
          dict(ida='zz-2050', account='3050-opening_balance_equity', source='manual', type='general', source_id=1, source_model='manual', credit=30)])
    assert check_gl_inventory()[1]['received_not_billed'] == 0.0


def test_a_profile_that_gives_the_role_no_account_reports_nothing_and_does_not_stop_the_check():
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**company.config, 'gl_defaults': {k: v for k, v in company.config['gl_defaults'].items() if k != 'received_not_billed'}}
    company.save()
    findings, checked = check_gl_inventory()
    assert not findings and checked['received_not_billed'] == 0.0 and checked['received_not_billed_account'] == ''
