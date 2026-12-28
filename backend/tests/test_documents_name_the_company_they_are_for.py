"""A document's ``company`` is the customer or vendor it is for (D2): the demo's invoices named companies the demo
no longer had, so the Add cash heading named one and the bill-to another. Held in the shipped bundle, and repaired
by command in a database loaded from it before."""
import json
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Purchase

BUNDLE = Path(__file__).resolve().parents[1] / 'demo-bundle.json'
#: Whose document it is, first to last (TransactionBaseModel.company_identity).
PARTY = {'Quote': ('customer_id', 'vendor_id'), 'Order': ('customer_id', 'vendor_id'),
         'Invoice': ('customer_id', 'vendor_id'), 'Purchase': ('vendor_id', 'customer_id')}


def test_every_document_in_the_demo_bundle_names_the_company_it_is_for():
    data = json.loads(BUNDLE.read_text())['data']
    orgs = {o['id']: o for o in data['orgs.OrgBase']}
    asked, wrong = 0, []
    for kind, keys in PARTY.items():
        for row in data[f'transactions.{kind}']:
            org = next((orgs[row[k]] for k in keys if row.get(k)), None)
            if org:
                asked += 1
                said = (row['company'].get('id'), row['company'].get('ida'), row['company'].get('name'))
                if said != (org['id'], org['ida'], org['company']):
                    wrong.append(f"{kind} {row['ida']}: {said}, for {org['company']}")
    assert not wrong, wrong[:10]
    assert asked > 100


@pytest.fixture
def renamed(db):
    """A posted invoice and a purchase whose companies were renamed with no save of the documents."""
    made = []
    for Model, party, kind in ((Invoice, 'customer', 'customer'), (Purchase, 'vendor', 'vendor')):
        org = OrgBase.objects.create(company=f'Old {kind}', org_type=kind, is_active=True)
        doc = Model.objects.create(**{party: org})
        assert doc.company['name'] == f'Old {kind}'
        OrgBase.objects.filter(pk=org.pk).update(company=f'New {kind}')
        made.append(doc)
    Invoice.objects.filter(pk=made[0].pk).update(dt_journaled=1_700_000_000_000)
    return made


def _names(docs):
    return [type(d).objects.get(pk=d.pk).company['name'] for d in docs]


def _run(*args):
    out = StringIO()
    call_command('repair_company_snapshots', *args, stdout=out)
    return out.getvalue()


@pytest.mark.usefixtures('demo_data')
def test_the_command_says_first_and_writes_when_told_with_a_backup(renamed, tmp_path, backup_file):
    before = [type(d).objects.filter(pk=d.pk).values('totals', 'status', 'dt_journaled').get() for d in renamed]
    said = _run()
    assert "'Old customer'" in said and "'New vendor'" in said and _names(renamed) == ['Old customer', 'Old vendor']
    with pytest.raises(CommandError, match='--backup'):
        _run('--apply')
    assert _names(renamed) == ['Old customer', 'Old vendor']
    note = tmp_path / 'before.sql'
    note.write_text('-- dump')
    with pytest.raises(CommandError, match='not a pg_dump'):
        _run('--apply', '--backup', str(note))
    assert _names(renamed) == ['Old customer', 'Old vendor']
    assert 'Applied: 2 ' in _run('--apply', '--backup', backup_file)
    assert _names(renamed) == ['New customer', 'New vendor']
    assert before == [type(d).objects.filter(pk=d.pk).values('totals', 'status', 'dt_journaled').get() for d in renamed]
    assert 'they are for: 0' in _run()


def test_it_is_refused_on_live_data(renamed):
    with pytest.raises(CommandError, match='live data'):
        _run()
    assert _names(renamed) == ['Old customer', 'Old vendor']


def test_a_posted_documents_next_save_names_its_company_as_it_is_now(renamed):
    """Why the repair is of the data: the program itself does not freeze the name."""
    invoice = Invoice.objects.get(pk=renamed[0].pk)
    invoice.save()
    assert _names(renamed)[0] == 'New customer'
