"""load_demo_data takes a file, so the file is a door: only the models a bundle is packed from, only
their columns, and no way in (review of the packer, 4). A refusal writes nothing."""
import hashlib
import json
import uuid

import pytest
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.services.package_manifest import manifest_path, stamp
from apps.core.models import Contact
from apps.transactions.models import Project

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('demo_data')]


def _load(tmp_path, data, models=None, **more):
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps({'mode': 'preserve_ids', 'demo_source_tag': 'loader-test', 'models': models or list(data),
                                'data': data, **more}))
    said = {path.name: {'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}}      # stamp() would refuse a malformed one
    manifest_path(path).write_text(json.dumps({'files': said}))
    call_command('load_demo_data', input=str(path), data_only=not more.get('settings'))


def _project():
    return {'id': 990001, 'uuid': str(uuid.uuid4()), 'name': 'Good row'}


def _contact(**more):
    return {'id': 990002, 'uuid': str(uuid.uuid4()), 'email': 'pat@example.fake', 'password': '!', **more}


@pytest.mark.parametrize('data, models, says', [
    ({'sessions.Session': [{'session_key': 'x'}]}, None, 'sessions.Session: no bundle carries'),
    ({'core.Setting': [{'id': 990003}]}, None, 'core.Setting: no bundle carries'),
    ({'core.Contact': [_contact()]}, ['transactions.Project'], "core.Contact: in data but not in"),
    ({'core.Contact': [_contact(nickname='P')]}, None, 'core.Contact 990002: not a column: nickname'),
    ({'core.Contact': [_contact(is_superuser=True)]}, None, 'is_superuser is given on this installation'),
    ({'core.Contact': [_contact(is_staff=True)]}, None, 'is_staff is given on this installation'),
    ({'core.Contact': [_contact(password=make_password(uuid.uuid4().hex))]}, None, 'password is a secret'),
    ({'orgs.OrgBase': [{'id': 990005, 'uuid': str(uuid.uuid4()), 'org_type': 'customer', 'config': {'ship_via': 'UPS'}}]},
     None, 'orgs.OrgBase 990005: config.ship_via: Extra inputs are not permitted'),
    ({'sync.Connection': [{'id': 990004, 'uuid': str(uuid.uuid4()), 'ida': 'conn-carrier-x', 'status': 'draft', 'encryption': {'key': 'x'}}]}, None,
     'encryption is a secret'),
], ids=['session', 'setting', 'unlisted', 'column', 'superuser', 'staff', 'password', 'envelope', 'secret'])
def test_the_whole_load_is_refused_and_nothing_is_written(tmp_path, data, models, says):
    data = {'transactions.Project': [_project()], **data}
    with pytest.raises(CommandError) as refused:
        _load(tmp_path, data, models)
    assert says in str(refused.value) and str(refused.value).startswith('Nothing loaded.')
    assert not Project.objects.filter(pk=990001).exists() and not Contact.objects.filter(pk=990002).exists()


def test_a_plain_bundle_loads(tmp_path):
    _load(tmp_path, {'core.Contact': [_contact()], 'transactions.Project': [_project()]})
    assert Project.objects.filter(pk=990001).exists()
    assert not Contact.objects.get(pk=990002).has_usable_password()


def test_an_orgs_envelopes_are_checked_as_its_kinds(tmp_path):
    from apps.orgs.models import OrgBase
    _load(tmp_path, {'orgs.OrgBase': [{'id': 990005, 'uuid': str(uuid.uuid4()), 'org_type': 'customer', 'company': 'Kind',
                                       'config': {'defaults': {'fields': {'ship_via': 'ups'}}}}]})
    assert OrgBase.objects.filter(pk=990005).exists()


@pytest.mark.parametrize('more, says', [({'mode': 'by_uuid'}, "its mode is 'by_uuid'"), ({'mode': None}, 'its mode is None'),
                                        ({'demo_source_tag': ' '}, 'no demo_source_tag'),
                                        ({'demo_source_tag': 'demo-baseline'}, "sample company's tag.*transactions.Project")])
def test_one_route_and_every_dataset_goes_by_a_tag_of_its_own(tmp_path, more, says):
    """The file chose the older route, which kept half of a refused dataset and made no ledger."""
    with pytest.raises(CommandError, match=says):
        _load(tmp_path, {'transactions.Project': [_project()]}, **more)
    assert not Project.objects.filter(pk=990001).exists()


def test_a_refused_bundle_writes_no_setting_either(tmp_path):
    from apps.core.models import Setting
    setting = {'uuid': str(uuid.uuid4()), 'ida': 'refused-1', 'name': 'Refused', 'scope': 'system',
               'purpose': 'wc:refused', 'parent_model': '', 'config': {}}
    with pytest.raises(CommandError, match='no bundle carries'):
        _load(tmp_path, {'core.Setting': [{'id': 990003}]}, settings=[setting])
    assert not Setting.objects.filter(purpose='wc:refused').exists()


# ── what a file may not give: a role, a connection, somebody else's record, a posting ─────────

@pytest.mark.parametrize('role', ['superuser', 'admin', 'accounting', 'support', 'agent', 'rep', ' Superuser', 'boss'])
def test_no_contact_comes_with_a_staff_role(tmp_path, role):
    with pytest.raises(CommandError, match='role .* is given on this installation'):
        _load(tmp_path, {'core.Contact': [_contact(role=role)]})
    assert not Contact.objects.filter(pk=990002).exists()


@pytest.mark.parametrize('role', ['customer', 'vendor', 'user', '', None])
def test_the_portal_roles_do(tmp_path, role):
    _load(tmp_path, {'core.Contact': [_contact(**({} if role is None else {'role': role}))]})
    assert Contact.objects.filter(pk=990002).exists()


def _connection(**more):
    return {'id': 990004, 'uuid': str(uuid.uuid4()), 'ida': 'conn-carrier-x', 'name': 'X', 'type': 'api', 'status': 'draft', **more}


@pytest.mark.parametrize('more', [{'ida': 'conn-mail'}, {'status': 'active'}, {'status': None}, {'role': 'accounting'},
                                  {'scope': {'vendor': [1]}}, {'owned_by': 'another database'}])
def test_only_a_draft_carrier_template_comes_as_a_connection(tmp_path, more):
    from apps.sync.models import Connection
    with pytest.raises(CommandError, match='only a draft carrier template'):
        _load(tmp_path, {'sync.Connection': [_connection(**more)]})
    _load(tmp_path, {'sync.Connection': [_connection()]})
    assert Connection.objects.get(pk=990004).status == 'draft'


@pytest.fixture
def real():
    """A customer of this installation, their contact and an open invoice."""
    from apps.orgs.models import Customer
    from apps.transactions.models import Invoice
    customer = Customer.objects.create(company='Real')
    return {'customer': customer.pk, 'contact': Contact.objects.create(email='real@example.fake').pk,
            'invoice': Invoice.objects.create(customer_id=customer.pk).pk}


def _row(pk=990010, **more):
    return {'id': pk, 'uuid': str(uuid.uuid4()), **more}


@pytest.mark.parametrize('label, row, says', [
    ('core.Contact', lambda r: _contact(role='customer', customer_id=r['customer']), 'customer_id {customer} names a orgs.OrgBase'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [{'id': r['customer']}]}}), 'refs.links.customer.id'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [{'id': str(r['customer'])}]}}), 'refs.links.customer.id'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [r['customer']]}}), 'refs.links.customer {customer}'),
    ('core.Contact', lambda r: _contact(refs={'links': {'friend': [{'id': 5}]}}), 'a record of no kind bundle_references knows'),
    ('core.Contact', lambda r: _contact(refs={'friend': [{'id': 5}]}), 'refs.friend.id 5 names a record of no kind'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [{'pk': r['customer']}]}}), 'refs.links.customer.pk {customer}'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [{'deeper': {'id': r['customer']}}]}}), 'refs.links.customer.deeper.id'),
    ('core.Contact', lambda r: _contact(refs={'customer': r['customer']}), 'refs.customer {customer} names a orgs.OrgBase'),
    ('core.Contact', lambda r: _contact(config={'customerId': r['customer']}), 'config.customerId {customer} names a orgs.OrgBase'),
    ('core.Contact', lambda r: _contact(config={'theirs': r['customer']}), 'config.theirs {customer} is a number under a name'),
    ('transactions.Invoice', lambda r: _row(company={'id': r['customer'], 'type': 'invoice'}), 'company.id {customer} names a orgs.OrgBase'),
    ('core.Contact', lambda r: _contact(config={'order': '5'}), "config.order '5' is not an id"),
    ('core.Contact', lambda r: _contact(config={'order': True}), 'config.order True is not an id'),
    ('transactions.Cash', lambda r: _row(amount='70.00', customer_id=True), 'customer_id True is not an id'),
    ('transactions.Cash', lambda r: _row(amount='70.00', customer_id=1.0), 'customer_id 1.0 is not an id'),
    ('transactions.Cash', lambda r: _row(amount='70.00', customer_id=str(r['customer'])), "customer_id '{customer}' is not an id"),
    ('transactions.Cash', lambda r: _row(amount='70.00', parent_model='invoice', parent_id=True), 'parent_id True is not an id'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [{'id': True}]}}), 'refs.links.customer.id True is not an id'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [True]}}), 'refs.links.customer True is not an id'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [{'id': 1.0}]}}), 'refs.links.customer.id 1.0 is not an id'),
    ('core.Contact', lambda r: _contact(refs={'links': {'customer': [{'id': ' 1 '}]}}), "refs.links.customer.id ' 1 ' is not an id"),
    ('communications.Email', lambda r: _row(email='x@example.fake', contact_id=r['contact']), 'contact_id {contact} names a core.Contact'),
    ('transactions.Cash', lambda r: _row(amount='70.00', customer_id=r['customer']), 'customer_id {customer}'),
    ('transactions.Cash', lambda r: _row(amount='70.00', parent_id=r['invoice']), 'a record of no kind bundle_references knows'),
    ('transactions.Cash', lambda r: _row(amount='70.00', parent_model='invoice', parent_id=r['invoice']), 'parent_id {invoice} names a transactions.Invoice'),
    ('transactions.Cash', lambda r: _row(amount='70.00', refs={'invoice_ids': [r['invoice']]}), 'refs.invoice_ids {invoice}'),
    ('transactions.Invoice', lambda r: _row(company={'id': r['customer']}), 'company.id {customer}'),
    ('accounts.GlJournal', lambda r: _row(source_model='invoice', source_id=r['invoice']), 'source_id {invoice}'),
    ('core.Pending', lambda r: _row(purpose='cash-application', dt_processed=1, model_name='invoice', record_id=str(r['invoice']),
                                    changes={'state': 'applied', 'amount': 100}), 'record_id {invoice}'),
    ('core.Pending', lambda r: _row(purpose='cash-application', dt_processed=1,
                                    changes={'state': 'applied', 'amount': 100, 'invoice_id': r['invoice']}), 'changes.invoice_id {invoice}'),
    ('core.Action', lambda r: _row(assigned_to=[{'id': r['contact']}]), 'assigned_to.id {contact}'),
    ('core.Action', lambda r: _row(parent_action_id=str(uuid.uuid4())), 'parent_action_id'),
], ids=lambda v: v if isinstance(v, str) else '')
def test_a_row_names_no_record_outside_its_file(tmp_path, real, label, row, says):
    """Loaded, each took hold of a record of this installation: its balance, its portal, its mail."""
    from apps.core.models.pending import Pending
    from apps.orgs.models import OrgBase
    owed = OrgBase.objects.get(pk=real['customer']).financial
    waiting = Pending.objects.count()
    with pytest.raises(CommandError) as refused:
        _load(tmp_path, {label: [row(real)]})
    assert says.format(**real) in str(refused.value)
    assert OrgBase.objects.get(pk=real['customer']).financial == owed and Pending.objects.count() == waiting


def test_the_loader_knows_what_every_id_column_of_a_bundle_names():
    """A column it does not know is refused with any number in it: a new one is added to bundle_references."""
    from django.apps import apps
    from django.db import models
    from apps.core.services.bundle_references import _SAID_BY, references
    from apps.core.services.demo_bundle import OPERATIONS_BUNDLE_MODELS
    unknown = [(label, f.attname) for label in OPERATIONS_BUNDLE_MODELS
               for f in apps.get_model(label)._meta.concrete_fields
               if f.attname.endswith('_id') and not f.is_relation and isinstance(f, models.IntegerField)
               and f.attname[:-3] not in _SAID_BY
               and any(ref.label is None for ref in references(label, {f.attname: 7}))]
    assert not unknown



@pytest.mark.parametrize('label, column, value', [
    ('transactions.Invoice', 'comments', {'process': [{'data': {'dt': 1, 'created': 2}}]}),       # journalized: 2 rows
    ('products.Item', 'config', {'service': {'billing': {'rounding': {'places': 2}}}}),           # WCHQ-SUB, as seeded
    ('transactions.WorkOrderLine', 'refs', {'bom': {'depth': 1}, 'bom_expand': {'depth': 1}}),
    ('core.Pending', 'changes', {'layer': {'build': 8.0}})])
def test_a_count_the_program_writes_is_no_unknown_number(label, column, value):
    """An installation that had posted an invoice, expanded a work order or built an item could not be packed."""
    from apps.core.services.bundle_references import references
    assert [ref for ref in references(label, {column: value}) if ref.fault] == []


def test_an_actions_contact_link_names_a_contact():
    from apps.core.services.bundle_references import references
    [ref] = references('core.Action', {'refs': {'contact_links': [{'id_contact': 7, 'dt': 1}]}})
    assert (ref.label, ref.value, ref.fault) == ('core.Contact', 7, '')


DAY = 1_700_000_000_000


def _entry(pk, debit=0, credit=0, **more):
    return {**_row(pk, account='1000-cash', debit=debit, credit=credit, ida='J', dt_document=DAY, dt_journaled=DAY,
                   source_model='invoice', source_id=990025), **more}


def _journal(*rows):
    """Entries with the invoice they are of."""
    return {'transactions.Invoice': [_row(990025, dt_created=DAY)], 'accounts.GlJournal': list(rows)}


@pytest.fixture
def cash_account():
    from apps.accounts.models import GlAccount
    return GlAccount.objects.get_or_create(ida='1000-cash', defaults={'name': 'Cash', 'type': 'asset'})[0]


def test_a_journal_that_would_not_post_does_not_load(tmp_path, cash_account, monkeypatch):
    from apps.accounts.models import GlJournal
    from apps.accounts.services import period_close

    def refused(rows, says):
        with pytest.raises(CommandError, match=says):
            _load(tmp_path, _journal(*rows))
        assert not GlJournal.objects.filter(pk__in=(990020, 990021)).exists()

    refused([_entry(990020, debit=5)], 'debits and credits differ by 5.00')
    refused([_entry(990020, debit=float('nan'))], 'debits and credits differ')
    refused([_entry(990020, debit=5), {**_entry(990021, credit=5), 'account': '9999-none'}], '9999-none is not an active account')
    with monkeypatch.context() as closed:
        closed.setattr(period_close, 'closed_through', lambda: 1_700_000_000_000)
        refused([_entry(990020, debit=5), _entry(990021, credit=5)], 'dated in a closed period')
    pair = lambda **more: [_entry(990020, debit=5, **more), _entry(990021, credit=5, **more)]
    refused(pair(source_model='', source_id=None), 'the entry of no document in the file')
    refused(pair(source_model='orgbase', source_id=7), 'the entry of no document in the file')
    refused(pair(dt_document=4_000_000_000_000), 'dated after today')
    refused(pair(dt_document=DAY - 1), 'dated before its document')
    refused([_entry(990020, debit=5), _entry(990021, credit=5, dt_document=DAY + 90 * 86_400_000)], 'differ by 5.00 on one date')
    refused(pair(dt_journaled=0), 'does not say when it was posted')
    refused(pair(reversal_of=7), 'reversal_of 7 names a accounts.GlJournal that is not in the file')
    _load(tmp_path, _journal(*pair()))
    assert GlJournal.objects.filter(pk__in=(990020, 990021)).count() == 2


def test_a_journal_does_not_load_beside_the_companys_own(tmp_path, cash_account):
    from apps.accounts.models import GlJournal
    from apps.transactions.models import Invoice
    GlJournal.objects.create(account='1000-cash', debit=1, ida='MINE')
    with pytest.raises(CommandError, match='has 1 journal entries of its own'):
        _load(tmp_path, _journal(_entry(990020, debit=5), _entry(990021, credit=5)))
    assert GlJournal.objects.count() == 1 and not Invoice.objects.filter(pk=990025).exists()


HOOKS = {'model': 'invoice', 'before': [{'set': {'status': 'paid'}}], 'clearance': {'required': False}}


def test_no_report_comes_with_a_hook(tmp_path):
    """A hook runs on the saves of others, and only a superuser writes one; bulk_create asked nobody."""
    from apps.core.models import Report
    row = _row(990040, name='Theirs', config={'hooks': HOOKS})
    with pytest.raises(CommandError, match='config.hooks carries hooks'):
        _load(tmp_path, {'core.Report': [row]})
    assert not Report.objects.filter(name='Theirs').exists()


def _access(**more):
    return {'uuid': str(uuid.uuid4()), 'ida': 'access-1', 'name': 'Theirs', 'scope': 'system', 'purpose': 'wc:model',
            'parent_model': 'invoice', 'config': {'access': {'customer': {'view': ['*'], 'edit': ['*']}}}, **more}


@pytest.mark.parametrize('settings_only', [True, False])
def test_no_setting_comes_with_role_access(tmp_path, settings_only):
    from apps.core.models import Setting
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps({'mode': 'preserve_ids', 'demo_source_tag': 'loader-test', 'settings': [_access()],
                                'data': {'transactions.Project': [_project()]}}))
    stamp(path, commit='')
    with pytest.raises(CommandError, match='config.access carries role access'):
        call_command('load_demo_data', input=str(path), settings_only=settings_only)
    assert not Setting.objects.filter(ida='access-1').exists() and not Project.objects.exists()


def test_a_file_whose_records_are_here_writes_nothing_and_is_still_judged(tmp_path):
    from apps.core.models import Setting
    data = {'transactions.Project': [_project()]}
    _load(tmp_path, data)
    setting = _access(purpose='wc:theirs', parent_model='', config={}, ida='theirs')
    _load(tmp_path, data, settings=[setting])
    assert not Setting.objects.filter(ida='theirs').exists()
    data['transactions.Project'][0]['colour'] = 'red'
    with pytest.raises(CommandError, match='not a column: colour'):
        _load(tmp_path, data)


@pytest.mark.parametrize('data, says', [
    ([], 'Its data is not lists of records'), ({'core.Pending': {}}, 'Its data is not lists of records'),
    ({'core.Contact': ['x']}, 'Its data is not lists of records'),
    ({'core.Pending': [_row(purpose='cash-application', dt_processed=1, changes=['x'])]}, r"changes \['x'\] is not an object"),
    ({'core.Pending': [_row(purpose='cash-application', dt_processed='soon', changes={})]}, "dt_processed 'soon' is not a whole number"),
    ({'accounts.GlJournal': [_entry(990020, debit='lots')]}, "debit 'lots' is not a value of its column"),
    ({'accounts.GlJournal': [_entry(990020, account=['x'])]}, r"account \['x'\] is not a plain value"),
    ({'core.Contact': [_contact(role=['admin'])]}, r"role \['admin'\] is not a plain value"),
    ({'core.Contact': [_contact(refs='x')]}, "refs 'x' is not an object"),
])
def test_a_malformed_row_is_refused_by_name_and_does_not_crash(tmp_path, data, says):
    if data == []:
        data = ['x']
    with pytest.raises(CommandError, match=says):
        _load(tmp_path, data)


def test_malformed_rows_are_named_together_whoever_calls():
    from apps.core.services.row_refusals import RowsRefused, refuse_rows
    with pytest.raises(RowsRefused) as refused:
        refuse_rows({'core.Contact': ['x', _contact(refs=[1], is_staff=True), _contact(is_staff=True)], 'orgs.OrgBase': 'x'},
                    ['core.Contact', 'orgs.OrgBase'], keeps_ids=False)
    assert len(refused.value.wrong) == 4, refused.value.wrong


def test_an_importer_that_gives_new_ids_takes_no_numeric_id(real):
    """The file's own row had a real customer's id, and its cash named that id."""
    from apps.core.services.row_refusals import RowsRefused, refuse_rows
    data = {'orgs.OrgBase': [_row(real['customer'], org_type='customer', company='Theirs')],
            'transactions.Cash': [_row(amount='70.00', customer_id=real['customer'])]}
    with pytest.raises(TypeError):
        refuse_rows(data, list(data))
    with pytest.raises(RowsRefused, match='customer_id .* that is not in the file'):
        refuse_rows(data, list(data), keeps_ids=False)
    with pytest.raises(RowsRefused, match='its id is used by another record here'):
        refuse_rows(data, list(data), keeps_ids=True)


def test_every_whole_number_column_of_a_bundle_is_known():
    """One that is neither a figure nor an id of a known kind is refused with any number in it."""
    from django.apps import apps
    from django.db import models
    from apps.core.services.bundle_references import references
    from apps.core.services.demo_bundle import OPERATIONS_BUNDLE_MODELS
    assert not [(label, f.attname) for label in OPERATIONS_BUNDLE_MODELS
                for f in apps.get_model(label)._meta.concrete_fields if isinstance(f, models.IntegerField)
                and any(ref.fault for ref in references(label, {f.attname: 7}))]


@pytest.mark.parametrize('label, column, number', [('communications.Touch', 'linkage_id', 5), ('core.Action', 'linkage', 5),
                                                   ('accounts.GlJournal', 'batch_id', 'b-5')])
def test_a_row_joins_no_group_of_this_installations_records(cash_account, label, column, number):
    from django.apps import apps
    from apps.core.services.row_refusals import RowsRefused, refuse_rows

    def judged(value):
        row = _entry(990020, batch_id=value) if label == 'accounts.GlJournal' else _row(**{column: value})
        with pytest.raises(RowsRefused) as refused:         # the key of no column keeps every case a refusal
            refuse_rows({label: [{**row, 'nothing': 1}]}, [label], keeps_ids=False)
        return [w for w in refused.value.wrong if 'is a group of records here' in w]
    apps.get_model(label).objects.create(**{column: number}, **({'account': '1000-cash'} if label == 'accounts.GlJournal' else {}))
    assert len(judged(number)) == 1 and not judged(type(number)(6)) and not judged(None)


def test_money_marked_processed_and_never_applied_does_not_load(tmp_path):
    with pytest.raises(CommandError, match='cash-application is work to do, not history'):
        _load(tmp_path, {'core.Pending': [_row(purpose='cash-application', dt_processed=1, changes={'state': 'pending'})]})


def test_a_dataset_that_puts_the_books_out_does_not_load(tmp_path):
    """A cash that says nothing of it is left, with no application to show for it."""
    from apps.transactions.models import Cash
    org = _row(990030, org_type='customer', company='Theirs')
    with pytest.raises(CommandError, match='The books do not balance with it'):
        _load(tmp_path, {'orgs.OrgBase': [org], 'transactions.Cash': [
            _row(990031, amount='70.00', available='0.00', type='cash-in', customer_id=990030)]})
    assert not Cash.objects.filter(pk=990031).exists()


def test_a_load_refused_at_its_end_leaves_no_setting_behind(tmp_path):
    """The settings were merged into the company's before the data could still be refused."""
    from apps.core.models import Setting
    setting = {'uuid': str(uuid.uuid4()), 'ida': 'refused-2', 'name': 'Refused', 'scope': 'system',
               'purpose': 'wc:refused', 'parent_model': '', 'config': {}}
    Project.objects.create(pk=990001, name='Mine')
    with pytest.raises(CommandError, match='990001: its id is used by another record here'):
        _load(tmp_path, {'transactions.Project': [_project()]}, settings=[setting])
    assert not Setting.objects.filter(purpose='wc:refused').exists()
    assert Project.objects.get(pk=990001).name == 'Mine'


def test_a_dry_run_writes_nothing(tmp_path):
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps({'mode': 'preserve_ids', 'demo_source_tag': 'loader-test',
                                'data': {'transactions.Project': [_project()]}}))
    stamp(path, commit='')
    call_command('load_demo_data', input=str(path), dry_run=True)
    assert not Project.objects.filter(pk=990001).exists()


def test_one_refusal_names_every_row_that_is_wrong():
    """Every importer asks refuse_rows, each with the models it takes (the received-bundle review)."""
    from apps.core.services.row_refusals import RowsRefused, refuse_rows
    refuse_rows({'core.Contact': [_contact()]}, ['core.Contact'], keeps_ids=False)
    with pytest.raises(RowsRefused) as refused:
        refuse_rows({'core.Contact': [{'uuid': f'u{n}', 'email': 'a@example.fake', 'is_staff': True} for n in range(25)],
                     'core.Setting': [{}]}, ['core.Contact'], keeps_ids=False)
    assert len(refused.value.wrong) == 26 and 'core.Contact u24' in refused.value.wrong[-1]
    assert str(refused.value).endswith('(and 6 more)')


@pytest.mark.parametrize('password', [make_password('x'), {'mode': 'update', 'value': 'x'}, ['x'], 'plain'])
def test_a_password_in_any_form_is_refused(password):
    from apps.core.services.row_refusals import RowsRefused, refuse_rows
    with pytest.raises(RowsRefused, match='password is a secret'):
        refuse_rows({'core.Contact': [_contact(password=password)]}, ['core.Contact'], keeps_ids=False)


def test_packing_leaves_out_what_the_bundle_does_not_hold(tmp_path):
    """A pointer at a deleted record would name whoever has that number where it is loaded."""
    kept = Contact.objects.create(email='kept@example.fake', role='support')
    Contact.objects.filter(pk=kept.pk).update(refs={'links': {'invoice': [{'id': 987654321}],
                                                                                     'contact': [{'id': kept.pk}]}})
    out = tmp_path / 'packed.json'
    call_command('pack_demo_bundle', '--all', '--output', str(out))
    [row] = [r for r in json.loads(out.read_text())['data']['core.Contact'] if r['id'] == kept.pk]
    assert row['refs']['links'] == {'invoice': [], 'contact': [{'id': kept.pk}]}
    assert row['role'] == 'user'


def test_packing_stops_at_a_number_it_does_not_know_and_mends_an_id_kept_as_text(tmp_path):
    out = tmp_path / 'packed.json'
    pat = Contact.objects.create(email='pat@example.fake')
    Contact.objects.filter(pk=pat.pk).update(refs={'links': {'contact': [{'id': str(pat.pk)}]}})
    call_command('pack_demo_bundle', '--all', '--output', str(out))
    [row] = [r for r in json.loads(out.read_text())['data']['core.Contact'] if r['id'] == pat.pk]
    assert row['refs']['links'] == {'contact': [{'id': pat.pk}]}
    Contact.objects.filter(pk=pat.pk).update(config={'theirs': 7})
    with pytest.raises(CommandError, match='Nothing packed. core.Contact .*config.theirs 7 is a number under a name'):
        call_command('pack_demo_bundle', '--all', '--output', str(out))


def test_a_lines_item_is_held_under_both_its_names():
    from apps.core.services.bundle_references import references
    assert [(r.path, r.label) for r in references('transactions.InvoiceLine', {'item': {'item_id': 7, 'id_num': 7}})] == [
        ('item.item_id', 'products.Item'), ('item.id_num', 'products.Item')]
