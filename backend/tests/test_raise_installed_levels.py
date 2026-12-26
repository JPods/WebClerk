"""raise_installed_levels: an installation made before the defaults changed. It raises 0 to 1 on the models an
installer fills, and nothing else."""
from io import StringIO

import uuid
import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.communications.models import Email
from apps.core.management.commands.raise_installed_levels import MODELS
from apps.core.models import Contact, Report, Setting
from apps.core.models.log import Log

pytestmark = pytest.mark.django_db


def _run(*args):
    out = StringIO()
    call_command('raise_installed_levels', *args, stdout=out)
    return out.getvalue()


def _levels():
    """Every row of every model with a level, but the Log the command writes."""
    return {(M._meta.label, pk): level for M in apps.get_models() if M._meta.managed and not M._meta.proxy
            and M is not Log and any(f.name == 'security_level' for f in M._meta.concrete_fields)
            for pk, level in M._base_manager.values_list('pk', 'security_level')}


@pytest.fixture
def owner():
    return Contact.objects.create_user(email='owner@example.com', name_first='Owner', role='admin', security_level=1)


@pytest.fixture
def installed(owner):
    """One row at 0 and one above it of each model, and rows at 0 of models that are not its business."""
    rows = {}
    for label in MODELS:
        Model = apps.get_model(label)
        own = (lambda code, Model=Model: {'code': code} if Model._meta.label == 'accounts.Currency' else {})
        first = Model._base_manager.order_by('pk').first()
        if first is None:
            first = Model._base_manager.bulk_create([Model(name='low', **own('XLO'))])[0]
        rows[label] = first.pk
        Model._base_manager.filter(pk=first.pk).update(security_level=0)
        Model._base_manager.bulk_create([Model(name='strict', security_level=4, **own('XHI'))])
    def hidden(label, **values):
        Model = apps.get_model(label)
        return Model._base_manager.bulk_create([Model(**values, security_level=0)])[0].pk
    hidden('products.Item', ida='hidden-item')
    hidden('docs.Document', name='hidden')
    hidden('sync.Bundle', connection_id=hidden('sync.Connection', name='hidden'))
    hidden('transactions.OrderLine', order_id=hidden('transactions.Order'))
    Log.objects.bulk_create([Log(purpose='audit', action='older', security_level=0)])
    return rows


def test_it_reports_by_name_and_writes_nothing(installed):
    before, logs = _levels(), Log.objects.count()
    said = _run()
    assert _levels() == before and Log.objects.count() == logs
    row = Setting.objects.get(pk=installed['core.Setting'])
    assert f'{row.pk}  {row.purpose}' in said and str(row.ida or row.name) in said and 'nothing is written' in said


def test_it_raises_only_those_rows_and_only_from_0(installed, owner):
    before = _levels()
    _run('--apply', '--by', 'OWNER@example.com')
    after = _levels()
    changed = {key: (before[key], after[key]) for key in before if before[key] != after[key]}
    assert changed == {key: (0, 1) for key, level in before.items() if level == 0 and key[0] in MODELS}
    assert {(label, pk) for label, pk in installed.items()} <= set(changed)
    assert Log.objects.get(action='older').security_level == 0
    log = Log.objects.get(action='levels_raised')
    assert log.user_id == owner.pk and log.config['details']['raised']['core.Report'] >= 1
    assert 'Nothing to raise' in _run('--apply', '--by', 'owner@example.com')
    assert Log.objects.filter(action='levels_raised').count() == 1


def test_it_writes_for_nobody_who_is_not_an_admin_here(installed):
    Contact.objects.create_user(email='sales@example.com', name_first='S', role='sales')
    before = _levels()
    for by in ([], ['--by', 'nobody@example.com'], ['--by', 'sales@example.com']):
        with pytest.raises(CommandError, match='needs --by'):
            _run('--apply', *by)
    with pytest.raises(CommandError, match='goes with --apply'):
        _run('--emails')
    assert _levels() == before


def test_an_email_is_raised_only_when_asked_and_to_its_contacts_level(owner):
    strict = Contact.objects.create(name_first='Strict', security_level=3)
    hidden = Contact.objects.create(name_first='Hidden', security_level=0)
    rows = [Email.objects.create(contact=c, email=f'{i}@example.com') for i, c in enumerate((strict, hidden, None))]
    Email.objects.update(security_level=0)
    assert 'Email: 4 at 0, 2 of them' in _run()
    Report.objects.create(name='low', security_level=0)
    _run('--apply', '--by', 'owner@example.com')
    assert set(Email.objects.values_list('security_level', flat=True)) == {0}
    _run('--apply', '--emails', '--by', 'owner@example.com')
    assert [Email.objects.get(pk=r.pk).security_level for r in rows] == [3, 0, 0]


def test_a_new_email_is_as_visible_as_its_contact_whoever_writes_it():
    from apps.core.services.contact_maintenance import maintain_contact_communications
    person = Contact.objects.create(name_first='P', security_level=1)
    assert Email.objects.create(contact=person, email='p@example.com').security_level == 1
    assert Email.objects.create(contact_id=person.pk, email='q@example.com', security_level=3).security_level == 3
    assert Email.objects.create(email='nobody@example.com').security_level == 0
    # A later save changes no level: what somebody hid stays hidden.
    row = Email.objects.get(email='p@example.com')
    row.security_level = 0
    row.save()
    assert Email.objects.get(pk=row.pk).security_level == 0
    # The maintenance job claims a record nobody owns.
    Contact.objects.filter(pk=person.pk).update(email='nobody@example.com')
    maintain_contact_communications(contact_id=person.pk)
    claimed = Email.objects.get(email='nobody@example.com')
    assert (claimed.contact_id, claimed.security_level) == (person.pk, 1)


def test_a_contact_at_0_is_listed_with_its_customer_and_never_raised(owner):
    from apps.orgs.models import OrgBase
    customer = OrgBase.objects.create(company='Visitor Co', org_type='customer', security_level=1)
    hidden = Contact.objects.create(name_first='Vera', name_last='Visitor', customer=customer, security_level=0)
    Report.objects.create(name='low', security_level=0)
    listed = f'{hidden.pk}  {hidden.ida or "Vera Visitor"}, customer Visitor Co'
    assert listed in _run() and f'{owner.pk}  ' not in _run().split('core.Contact:')[1]
    assert listed in _run('--apply', '--emails', '--by', 'owner@example.com')
    assert Contact.objects.get(pk=hidden.pk).security_level == 0


def test_a_row_is_left_out_by_number_and_the_log_names_what_was_raised(installed, owner):
    keep, other = Report.objects.create(name='kept hidden', security_level=0), Report.objects.create(name='x', security_level=0)
    for bad in ('core.Report', 'core.Report:none', 'core.Report:99999999', f'products.Item:{keep.pk}'):
        with pytest.raises(CommandError, match='--except'):
            _run('--apply', '--by', 'owner@example.com', '--except', bad)
    said = _run('--apply', '--by', 'owner@example.com', '--except', f'core.Report:{keep.pk}')
    assert 'kept hidden -- left out, as asked' in said
    assert Report.objects.get(pk=keep.pk).security_level == 0 and Report.objects.get(pk=other.pk).security_level == 1
    ids = Log.objects.get(action='levels_raised').config['details']['ids']
    assert other.pk in ids['core.Report'] and keep.pk not in ids['core.Report']
    assert installed['core.Setting'] in ids['core.Setting']


def test_a_setting_that_holds_a_credential_is_named_and_never_raised(owner):
    row = Setting._base_manager.bulk_create([Setting(name='old', ida='old', purpose='wc:zz_old', scope='system',
                                                     security_level=0, config={'mail': {'password': uuid.uuid4().hex}})])[0]
    said = _run('--apply', '--by', 'owner@example.com')
    assert f'{row.pk}  wc:zz_old old old -- NOT RAISED, holds a credential: config.mail.password' in said
    assert row.config['mail']['password'] not in said and Setting.objects.get(pk=row.pk).security_level == 0
