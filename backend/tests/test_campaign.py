"""Campaigns are the source_name list (Bill, 2026-11-28: "The list of active campaign records should
comprise the source_name list"; "campaigns view everyone, edit sales, admin+").

Access is tested as each role sees it through the API, and every write is read back from the
database: a save that drops a field the role may not edit still answers 200.
"""
import importlib
import secrets

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.core.services import access, select_lists
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import OrgBase
from apps.support.models import Campaign
from apps.support.services import campaigns
from apps.transactions.models import Invoice, Order

pytestmark = pytest.mark.django_db

MIGRATION = importlib.import_module('apps.core.migrations.0081_campaigns_are_the_source_name_list')


@pytest.fixture(autouse=True)
def _fresh():
    campaigns.clear()
    access.clear_cache()
    yield
    campaigns.clear()


def _person(role=None, **kw):
    email = f'{role or "su"}-{secrets.token_hex(3)}@example.com'
    if role is None:
        return Contact.objects.create_superuser(email=email, password=secrets.token_urlsafe(16))
    return Contact.objects.create(email=email, name_first=role, role=role, **kw)


def _client(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def _campaign(name, **kw):
    return Campaign.objects.create(name=name, status=kw.pop('status', 'active'), security_level=1, **kw)


# ── the list ──────────────────────────────────────────────────────────

def test_the_active_campaigns_are_the_source_name_list_of_every_model_that_names_one():
    _campaign('spring mailer')
    _campaign('old show', status='closed')
    for model in ('contact', 'customer', 'vendor', 'order', 'invoice', 'quote', 'purchase', 'receipt', 'workorder'):
        listed = select_lists.lists(model)['source_name']
        assert 'spring mailer' in listed and 'old show' not in listed, model
    # An item cross-reference's source_name is the supplier's name for the item, not a campaign.
    assert 'source_name' not in select_lists.lists('item_xref')


def test_no_active_campaign_means_no_list_and_no_check():
    Campaign.objects.update(status='closed')
    assert 'source_name' not in select_lists.lists('contact')
    save_record(Actor.system('test'), {'email': 'free@example.com', 'source_name': 'anything'}, model_key='contact')


def test_the_door_checks_a_source_name_against_the_campaigns():
    _campaign('known')
    with pytest.raises(Refused) as refused:
        save_record(Actor.system('test'), {'email': 'a@example.com', 'source_name': 'unknown'}, model_key='contact')
    assert refused.value.code == 'value_not_listed'
    saved = save_record(Actor.system('test'), {'email': 'b@example.com', 'source_name': 'known'}, model_key='contact')
    assert Contact.objects.get(pk=saved.record['id']).source_name == 'known'


def test_a_closed_campaign_is_off_the_list_but_records_that_name_it_still_save():
    old = _campaign('last year')
    saved = save_record(Actor.system('test'), {'email': 'c@example.com', 'source_name': 'last year'}, model_key='contact')
    Campaign.objects.filter(pk=old.pk).update(status='closed')
    campaigns.clear()
    contact = Contact.objects.get(pk=saved.record['id'])
    save_record(Actor.system('test'), {'name_first': 'Cy'}, model_key='contact', record_id=contact.pk,
                expected_version=contact.version)
    assert Contact.objects.get(pk=contact.pk).source_name == 'last year'


def test_the_definition_a_screen_reads_carries_the_campaigns_as_the_list():
    _campaign('fall flyer')
    _campaign('gone', status='closed')
    client = _client(_person())
    r = client.get('/wcapi/setting/', {'parent_model': 'customer', 'purpose': 'wc:model', 'limit': 1},
                   HTTP_HOST='localhost')
    assert r.status_code == 200, r.content[:300]
    body = r.json()
    row = ((body.get('data') or body).get('results') or [])[0]
    options = row['config']['selectlists']['source_name']
    assert {'value': 'fall flyer', 'label': 'fall flyer'} in options
    assert 'gone' not in {o['value'] for o in options}
    assert [o['value'] for o in options] == [o['value'] for o in campaigns.options()]


# ── adding a value makes a campaign ───────────────────────────────────

def test_a_person_asked_to_add_a_source_name_makes_a_campaign_if_their_role_may():
    _campaign('known')
    sales, warehouse = _person('sales'), _person('warehouse')
    assert campaigns.may_add(Actor(user=sales)) and not campaigns.may_add(Actor(user=warehouse))

    r = _client(sales).post('/wcapi/_selectlist/', {'model': 'customer', 'field': 'source_name', 'add': 'radio ad'},
                            format='json', HTTP_HOST='localhost')
    assert r.status_code == 200, r.content[:300]
    assert Campaign.objects.get(name='radio ad').status == 'active'
    assert 'radio ad' in select_lists.lists('order')['source_name']

    r = _client(warehouse).post('/wcapi/_selectlist/', {'model': 'customer', 'field': 'source_name', 'add': 'tv ad'},
                                format='json', HTTP_HOST='localhost')
    assert r.status_code == 403, r.content[:300]
    assert not Campaign.objects.filter(name='tv ad').exists()


def test_the_refusal_says_whether_the_person_may_add_it():
    _campaign('known')
    su = _person()
    with pytest.raises(Refused) as refused:
        save_record(Actor(user=su), {'email': 'd@example.com', 'source_name': 'new one'}, model_key='contact')
    assert refused.value.code == 'value_not_listed'
    assert refused.value.details['may_add'] == {'source_name': True}


def test_the_source_name_list_is_not_replaced_as_a_list():
    with pytest.raises(Refused) as refused:
        select_lists.replace_list('contact', 'source_name', [{'value': 'x', 'label': 'x'}], actor=Actor.system('test'))
    assert refused.value.code == 'list_is_campaigns'


# ── access, as each role sees it, read back ───────────────────────────

def _put(client, pk, body):
    return client.put(f'/wcapi/campaign/{pk}/', body, format='json', HTTP_HOST='localhost')


def test_sales_makes_and_edits_a_campaign_but_does_not_delete_it():
    client = _client(_person('sales'))
    r = client.post('/wcapi/campaign/', {}, format='json', HTTP_HOST='localhost')   # `new`: saved empty
    assert r.status_code in (200, 201), r.content[:300]
    made = Campaign.objects.order_by('-pk').first()
    assert made.name.startswith(campaigns.UNNAMED) and made.status == 'closed'
    assert made.name not in select_lists.lists('contact').get('source_name', ())
    r = _put(client, made.pk, {'version': made.version, 'name': 'county fair', 'cost': '250.00',
                               'publication': 'Fairgrounds'})
    assert r.status_code == 200, r.content[:300]
    made.refresh_from_db()
    assert (made.name, made.status, made.cost, made.publication) == ('county fair', 'active', 250, 'Fairgrounds')
    assert 'county fair' in select_lists.lists('contact')['source_name']

    r = _put(client, made.pk, {'version': made.version, 'cost': '300.00', 'plan.leads': 40})
    assert r.status_code == 200, r.content[:300]
    made.refresh_from_db()
    assert made.cost == 300 and made.plan.get('leads') == 40

    r = client.delete(f'/wcapi/campaign/{made.pk}/', HTTP_HOST='localhost')
    assert r.status_code == 403, r.content[:300]
    assert Campaign.objects.filter(pk=made.pk).exists()


@pytest.mark.parametrize('role', ['accounting', 'production', 'warehouse', 'support'])
def test_the_other_employees_see_campaigns_and_change_nothing(role):
    made = _campaign('trade expo', cost=100)
    client = _client(_person(role))
    r = client.get('/wcapi/campaign/', {'limit': 200}, HTTP_HOST='localhost')
    assert r.status_code == 200, r.content[:300]
    rows = (r.json().get('data') or r.json()).get('results') or []
    assert any(row['id'] == made.pk and row['name'] == 'trade expo' for row in rows)

    _put(client, made.pk, {'version': made.version, 'cost': '999.00'})
    made.refresh_from_db()
    assert made.cost == 100

    before = Campaign.objects.count()
    r = client.post('/wcapi/campaign/', {}, format='json', HTTP_HOST='localhost')
    assert r.status_code >= 400 and Campaign.objects.count() == before


def test_nobody_types_the_tally():
    made = _campaign('mailer')
    for user in (_person('sales'), _person('admin')):
        made.refresh_from_db()
        _put(_client(user), made.pk, {'version': made.version, 'tally.leads': 999})
        made.refresh_from_db()
        assert made.tally.get('leads') != 999


def test_admin_deletes_a_campaign_no_record_names():
    made = _campaign('typo campaign')
    r = _client(_person('admin')).delete(f'/wcapi/campaign/{made.pk}/', HTTP_HOST='localhost')
    assert r.status_code in (200, 204), r.content[:300]
    assert not Campaign.objects.filter(pk=made.pk).exists()


def test_a_customer_login_sees_no_campaigns():
    _campaign('private')
    r = _client(_person('customer')).get('/wcapi/campaign/', HTTP_HOST='localhost')
    rows = ((r.json().get('data') or r.json()).get('results') or []) if r.status_code == 200 else []
    assert not any(row.get('name') == 'private' for row in rows)


# ── a name records hold ───────────────────────────────────────────────

def test_a_name_records_hold_is_not_changed_and_that_campaign_is_not_deleted():
    used = _campaign('referral night')
    Contact.objects.create(email='e@example.com', source_name='referral night')
    su = Actor(user=_person())
    with pytest.raises(Refused) as refused:
        save_record(su, {'name': 'renamed'}, model_key='campaign', record_id=used.pk, expected_version=used.version)
    assert refused.value.code == 'campaign_name_in_use'
    from apps.core.services.delete import delete_record
    with pytest.raises(Refused) as refused:
        delete_record(su, 'campaign', used.pk)
    assert refused.value.code == 'campaign_in_use'

    unused = _campaign('spelled wrnog')
    save_record(su, {'name': 'spelled wrong'}, model_key='campaign', record_id=unused.pk, expected_version=unused.version)
    assert Campaign.objects.get(pk=unused.pk).name == 'spelled wrong'


# ── the tally ─────────────────────────────────────────────────────────

def test_the_tally_counts_what_names_the_campaign_within_its_period():
    show = _campaign('home show', dt_start=1_000, dt_end=2_000)
    in_period, before = 1_500, 500

    def dated(obj, dt, **fields):
        type(obj).objects.filter(pk=obj.pk).update(dt_created=dt, source_name='home show', **fields)

    dated(Contact.objects.create(email='f@example.com'), in_period)
    dated(Contact.objects.create(email='g@example.com'), before)
    dated(OrgBase.objects.create(org_type='customer', company='Show Co'), in_period)
    dated(Order.objects.create(status='open'), in_period, totals={'amount': 100.0})
    dated(Invoice.objects.create(status='released'), in_period, totals={'amount': 80.0, 'cost': 50.0, 'margin': 30.0})
    dated(Invoice.objects.create(status='canceled'), in_period, totals={'amount': 1000.0, 'cost': 1.0, 'margin': 999.0})

    figures = campaigns.recount(show)
    assert {k: figures[k] for k in ('leads', 'customers', 'orders', 'value_orders', 'invoices',
                                    'value_invoices', 'cost_invoices', 'margin')} == \
        {'leads': 1, 'customers': 1, 'orders': 1, 'value_orders': 100.0, 'invoices': 1,
         'value_invoices': 80.0, 'cost_invoices': 50.0, 'margin': 30.0}
    assert Campaign.objects.get(pk=show.pk).tally['leads'] == 1 and figures['dt_tallied'] > 0


def test_saving_a_campaign_counts_it_and_the_command_counts_them_all(capsys):
    su = Actor(user=_person())
    saved = save_record(su, {'name': 'web banner'}, model_key='campaign')
    assert Campaign.objects.get(pk=saved.record['id']).tally['dt_tallied'] > 0
    call_command('tally_campaigns')
    assert 'tallied' in capsys.readouterr().out


# ── existing values stay valid ────────────────────────────────────────

def test_every_value_a_record_holds_gets_a_campaign():
    Contact.objects.create(email='h@example.com', source_name='mac_contacts_test')
    Campaign.objects.filter(name='mac_contacts_test').delete()
    MIGRATION.make_campaigns(django_apps, None)
    made = Campaign.objects.get(name='mac_contacts_test')
    assert (made.status, made.security_level) == ('active', 1)          # employees see it
    for value in MIGRATION.SEEDED + MIGRATION.CODE_WRITES:
        assert Campaign.objects.filter(name=value).exists(), value


def test_a_loader_that_writes_outside_the_door_leaves_no_value_without_a_campaign():
    Contact.objects.create(email='i@example.com', source_name='walk-in test')
    assert campaigns.cover_stored_values() == ['walk-in test']
    assert campaigns.cover_stored_values() == []


def test_no_definition_keeps_a_source_name_list():
    setting = Setting.objects.filter(purpose='wc:model', parent_model='contact').first()
    config = dict(setting.config or {})
    config['selectlists'] = {**(config.get('selectlists') or {}), 'source_name': [{'value': 'stale', 'label': 'stale'}]}
    Setting.objects.filter(pk=setting.pk).update(config=config)
    MIGRATION.drop_stored_lists(django_apps, None)
    assert 'source_name' not in (Setting.objects.get(pk=setting.pk).config.get('selectlists') or {})


# ── merge and clean-up (Bill, 2026-11-28: "merge and clean up") ───────

def _held(name):
    from apps.core.models import Contact as C
    return (C.objects.filter(source_name=name).count(), OrgBase.objects.filter(source_name=name).count(),
            Invoice.objects.filter(source_name=name).count())


def test_a_merge_moves_every_record_to_the_kept_name_journalized_invoices_too():
    from apps.core.models.log import Log
    _campaign('trade show test'), _campaign('trade_show_test')
    contact = Contact.objects.create(email='m@example.com', source_name='trade show test')
    org = OrgBase.objects.create(org_type='customer', company='Merge Co', source_name='trade show test')
    invoice = Invoice.objects.create(status='released')
    Invoice.objects.filter(pk=invoice.pk).update(source_name='trade show test', dt_journaled=1_700_000_000_000,
                                                 totals={'amount': 40.0, 'cost': 10.0, 'margin': 30.0})
    before = {k: type(o).objects.get(pk=o.pk).version for k, o in (('c', contact), ('o', org), ('i', invoice))}

    moved = campaigns.merge('trade show test', 'trade_show_test')
    assert moved == {'contact': 1, 'orgbase': 1, 'invoice': 1}
    assert _held('trade show test') == (0, 0, 0) and _held('trade_show_test') == (1, 1, 1)
    journalized = Invoice.objects.get(pk=invoice.pk)
    assert journalized.dt_journaled == 1_700_000_000_000 and journalized.totals['amount'] == 40.0
    after = {k: type(o).objects.get(pk=o.pk).version for k, o in (('c', contact), ('o', org), ('i', invoice))}
    assert all(after[k] == before[k] + 1 for k in before)          # an open form reloads first
    assert not Campaign.objects.filter(name='trade show test').exists()
    kept = Campaign.objects.get(name='trade_show_test')
    assert (kept.tally['leads'], kept.tally['customers'], kept.tally['invoices']) == (1, 1, 1)
    rows = Log.objects.filter(purpose='audit', action='source_name_rewritten')
    assert {r.model_name: r.config['details']['ids'] for r in rows} == \
        {'contact': [contact.pk], 'orgbase': [org.pk], 'invoice': [invoice.pk]}


def test_a_merge_names_campaigns_that_exist():
    _campaign('only one')
    with pytest.raises(Refused) as refused:
        campaigns.merge('only one', 'nowhere')
    assert refused.value.code == 'campaign_not_found'
    assert Campaign.objects.filter(name='only one').exists()


def test_closing_takes_a_campaign_off_the_list_and_records_keep_it():
    _campaign('fable-assessor-test')
    Contact.objects.create(email='n@example.com', source_name='fable-assessor-test')
    assert campaigns.close('fable-assessor-test') is True and campaigns.close('fable-assessor-test') is False
    assert Campaign.objects.get(name='fable-assessor-test').status == 'closed'
    assert 'fable-assessor-test' not in select_lists.lists('contact').get('source_name', ())
    assert Contact.objects.filter(source_name='fable-assessor-test').count() == 1


def test_the_command_reports_counts_and_writes_only_with_apply(capsys, backup_file):
    from django.core.management.base import CommandError
    _campaign('web test'), _campaign('website test'), _campaign('junk test')
    Contact.objects.create(email='o@example.com', source_name='web test')
    Order.objects.filter(pk=Order.objects.create(status='open').pk).update(source_name='web test')

    call_command('merge_campaigns', 'web test=website test', '--close', 'junk test')
    out = capsys.readouterr().out
    assert "would merge 'web test' into 'website test': 2 records (contact 1, order 1)" in out
    assert "would close 'junk test'" in out and 'Nothing was written' in out
    assert Campaign.objects.filter(name='web test').exists() and Campaign.objects.get(name='junk test').status == 'active'

    call_command('merge_campaigns', 'web test=website test', '--close', 'junk test', '--apply', '--backup', backup_file)
    out = capsys.readouterr().out
    assert "merged 'web test' into 'website test': 2 records" in out and "closed 'junk test'" in out
    assert not Campaign.objects.filter(name='web test').exists()
    assert Order.objects.filter(source_name='website test').count() == 1

    with pytest.raises(CommandError):
        call_command('merge_campaigns', 'nothere=website test')
