"""A command that deletes or rewrites business records runs on demo, training or dev data only (Bill, Q569),
and no command drops the tables."""
import pytest
from django.core.management import CommandError, call_command, get_commands

from apps.core.models import Action, Contact, Log
from apps.core.services import data_set
from tests.test_base_model_pydantic import TempModel  # noqa: F401  a core model with no table: a reset passes it by

pytestmark = pytest.mark.django_db


def test_live_data_is_not_reset(monkeypatch):
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'live')
    action = Action.objects.create(status='open', security_level=1)
    with pytest.raises(CommandError, match='live data'):
        call_command('reset_database', confirm=True, apps=['core'])
    assert Action.objects.filter(pk=action.pk).exists()


def test_a_demo_database_is_reset_only_with_confirm_and_keeps_its_log(monkeypatch):
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'demo')
    Action.objects.create(status='open', security_level=1)
    log = Log.write('audit', 'updated')
    call_command('reset_database', apps=['core'])
    assert Action.objects.exists()
    call_command('reset_database', confirm=True, apps=['core'])
    assert not Action.objects.exists() and Log.objects.filter(pk=log.pk).exists()


def test_no_command_drops_every_table():
    assert 'reset_migrations' not in get_commands()


@pytest.fixture
def held():
    """A record of each kind these commands delete or rewrite."""
    from apps.accounts.models import GlAccount, Term
    from apps.docs.models import Document
    from apps.orgs.models import OrgBase
    from apps.products.models import Item
    from apps.products.models.bill_of_material import BillOfMaterial
    from apps.transactions.models import Order
    items = [Item.objects.create(sku=f'KEPT-{n}', name='Kept', security_level=1) for n in (1, 2)]
    return [Term.objects.create(ida='KEPT', name='Kept'), OrgBase.objects.create(company='Kept', org_type='customer'), *items,
            BillOfMaterial.objects.create(parent_item=items[0], child_item=items[1], quantity=1),
            Order.objects.create(status='open', security_level=1), Document.objects.create(name='kept.pdf', security_level=1),
            GlAccount.objects.create(ida='9871-kept', name='Kept'),
            Contact.objects.create(email='kept@placeholder.local', name_first='Kept')]


def _stored(records):
    return [type(r).objects.filter(pk=r.pk).values().first() for r in records]


@pytest.mark.parametrize('command, args', [
    ('populate_dummy_data', []),
    ('data_rework_trans', []),
    ('seed_sample_bom', []),
    ('seed_demo', []),
    ('seed_demo', ['--force']),
    ('seed_org_parties', []),
    ('populate_demo_aspects', []),
    ('populate_dummy_sales_orders', []),
    ('center_demo_dates', ['--apply']),
    ('cleanup_document_paths', []),
    ('contact_email_cleanup', []),
    ('dedup_gl_accounts', []),
    ('seed_terms', ['--force']),
    ('seed_qa_templates', ['--force']),
    ('seed_time_billing_items', ['--force']),
    ('customer_transaction_maintenance', []),
])
def test_live_data_is_neither_deleted_nor_rewritten(monkeypatch, held, command, args, backup_file):
    if '--apply' in args:
        args = [*args, '--backup', backup_file]
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'live')
    before, items = _stored(held), type(held[2]).objects.count()
    with pytest.raises(CommandError, match='live data'):
        call_command(command, *args)
    assert _stored(held) == before and type(held[2]).objects.count() == items


def test_a_table_is_dropped_before_a_load_only_on_demo_data(monkeypatch, tmp_path, held):
    from apps.accounts.models import Term
    none = tmp_path / 'none.json'
    none.write_text('[]')
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'live')
    with pytest.raises(CommandError, match='live data'):
        call_command('data_load_json', 'accounts.Term', str(none), drop=True)
    assert Term.objects.filter(ida='KEPT').exists()
    call_command('data_load_json', 'accounts.Term', str(none))          # a load that drops nothing is any data's
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'demo')
    call_command('data_load_json', 'accounts.Term', str(none), drop=True)
    assert not Term.objects.exists()


def test_dummy_data_replaces_demo_data(monkeypatch, held):
    from apps.accounts.models import Term
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'demo')
    call_command('populate_dummy_data', count=0, apps=['accounts'])
    assert not Term.objects.exists()


@pytest.mark.parametrize('command, args', [
    ('populate_dummy_data', ['--dry-run']), ('seed_org_parties', ['--dry-run']),
    ('populate_demo_aspects', ['--dry-run']), ('center_demo_dates', []), ('cleanup_document_paths', ['--dry-run']),
    ('contact_email_cleanup', ['--dry-run']), ('contact_email_cleanup', ['--health']), ('seed_terms', []),
    ('customer_transaction_maintenance', ['--no-assign-missing']), ('customer_transaction_maintenance', ['--dry-run'])])
def test_what_reports_or_only_adds_still_runs_on_live_data(monkeypatch, held, command, args):
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'live')
    if command == 'customer_transaction_maintenance':
        args = [*args, '--target-customers', str(held[1].pk)]
    call_command(command, *args)
