"""A fresh install, used: what install.sh does on an empty database, then the real HTTP door.

Browser pass 2026-12-26: the suite passed (6000+) while a real install was unusable. The tests
before this one set role data by hand, started from a database conftest had already given full
access lists, or acted as a role no install's owner has. This one reads only what an install
ships:

    migrate (the test database), seed_freshstart once, unpack_init_bundle,
    add_owner --link --data demo (which loads the demo data), sync_agent_logins,

then, signed in as the API signs people in (tests/utils.sign_in), as the owner and as one login of
each employee role that the owner made by invitation (contact form, Invite to sign in, the link,
/wcapi/accept/): every list the navigation offers, one record form of each of those models, clone
on an order, the dashboard cards, the name filter of the party lists, the Report menu.

The install and every request run once (the ``install`` fixture), inside one transaction that is
rolled back; the tests assert on what was recorded. Nothing here writes role data, a security
level or a Setting: if the install does not ship it, the test fails.

KNOWN DEFECTS are marked xfail(strict=True) by number, per login and model. When the fix lands the
mark turns the suite red, and the mark comes off.
"""
import io
import json
import re
import secrets
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import Client, override_settings

from apps.core.services import access
from tests.utils import sign_in

BACKEND = Path(__file__).resolve().parent.parent
OWNER = 'owner'
#: One login for each role of the company's own people; the owner is the superuser.
ROLES = tuple(role for role in access.EMPLOYEE_ROLES if role != 'superuser')
LOGINS = (OWNER, *ROLES)


def _navigation_models():
    """The lists the navigation offers: the sidebar's models (AppSidebar.tsx ALL_MODELS, less the
    agenda page) and every model a shipped dashboard card links to (init-bundle.json)."""
    sidebar = (BACKEND.parent / 'frontend' / 'src' / 'layout' / 'AppSidebar.tsx').read_text()
    listed = re.search(r'const ALL_MODELS = \[([^\]]+)\]', sidebar)
    assert listed, 'AppSidebar.tsx no longer names ALL_MODELS: read the navigation where it is now'
    models = [name for name in re.findall(r"'([a-z_]+)'", listed.group(1)) if name != 'agenda']
    cards = next(s for s in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']
                 if s.get('purpose') == 'wc:dd_card')['config']
    on_a_dashboard = {name for board in cards['dashboards'].values() for row in board['rows'] for name in row}
    for name in sorted(on_a_dashboard):
        link = (cards['cards'].get(name) or {}).get('link') or ''
        if link == f'/{name}' and name not in models:
            models.append(name)
    return tuple(models)


NAV = _navigation_models()
PARTY_LISTS = ('customer', 'vendor', 'rep', 'manufacturer', 'employee')

# ── known defects, by number (working/audit/fixes/browser-pass-int.md) ──────────────────────
# Each mark is strict: the day the fix lands the test passes, the suite goes red, the mark comes off.
#: Where the owner's and the agent logins' own contacts and their emails are found: a known defect of its own.
OWNERS_OWN = {'contact': 'pk__in', 'email': 'contact_id__in'}
EVERY_LIST = [pytest.param(who, model, id=f'{who}-{model}') for who in LOGINS for model in NAV]


def _card_names():
    cards = next(s for s in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']
                 if s.get('purpose') == 'wc:dd_card')['config']
    shown = {name for board in cards['dashboards'].values() for row in board['rows'] for name in row}
    return sorted(name for name in shown
                  if (cards['cards'].get(name) or {}).get('metrics') and not cards['cards'][name].get('server_action'))


def _rows(answer):
    data = (answer.json() or {}).get('data') or {}
    return data.get('total', len(data.get('records') or data.get('results') or []))


def _json(client, method, path, body=None):
    send = getattr(client, method)
    return send(path, json.dumps(body or {}), content_type='application/json') if method != 'get' else send(path, body or {})


def _install():
    """install.sh's steps, in its order, each run once. Returns the owner."""
    from apps.accounts.models import Term
    from apps.core.models import Contact, Report, Setting
    # conftest gives every test database a company profile, two Terms and full access lists, which
    # no new installation has: they are taken out, so what is here is what the steps below make.
    Setting.objects.all().delete()
    Term.objects.all().delete()
    access.clear_cache()
    assert not Contact.objects.exists() and not Report.objects.exists(), 'the database is not empty'
    out = io.StringIO()
    call_command('seed_freshstart', stdout=out, stderr=out)
    call_command('unpack_init_bundle', input=str(BACKEND / 'init-bundle.json'), stdout=out, stderr=out)
    import os
    here = os.getcwd()
    os.chdir(BACKEND)                       # load_demo_data reads demo-bundle.json from the backend folder
    try:
        call_command('add_owner', email='owner@install.fake', first='Olive', last='Owner',
                     link=True, data='demo', stdout=out, stderr=out)
    finally:
        os.chdir(here)
    call_command('sync_agent_logins', stdout=out, stderr=out)      # after the owner, as install.sh has it
    said = out.getvalue()
    link = re.search(r'/accept\?c=(\d+)&t=(\S+)', said)
    assert link, said[-2000:]
    accepted = _json(Client(), 'post', '/wcapi/accept/',
                     {'c': int(link.group(1)), 't': link.group(2), 'password': secrets.token_urlsafe(16)})
    assert accepted.status_code == 200, accepted.content
    return Contact.objects.get(email='owner@install.fake'), said


def _invited(owner_client, role):
    """The owner makes a contact on the contact form, invites it, and the person accepts the link."""
    from apps.core.models import Contact
    made = _json(owner_client, 'post', '/wcapi/contact/')
    assert made.status_code == 200, made.content
    contact_id = made.json()['data']['id']
    saved = _json(owner_client, 'put', f'/wcapi/contact/{contact_id}/',
                  {'name_first': role.title(), 'name_last': 'Invited', 'role': role, 'email': f'{role}@install.fake'})
    assert saved.status_code == 200, saved.content
    invited = _json(owner_client, 'post', f'/wcapi/contact/{contact_id}/invite/')
    assert invited.status_code == 200, invited.content
    link = re.search(r'/accept\?c=(\d+)&t=(\S+)', invited.json()['data']['result']['link'])
    accepted = _json(Client(), 'post', '/wcapi/accept/',
                     {'c': int(link.group(1)), 't': link.group(2), 'password': secrets.token_urlsafe(16)})
    assert accepted.status_code == 200, accepted.content
    return Contact.objects.get(pk=contact_id)


def _published(model_cls, model_key):
    """Every row but one hidden on purpose: an item starts unpublished, at level 0, until somebody
    publishes it (access.PUBLISHED_MODELS); the install makes WC_HQ's subscription items so."""
    rows = model_cls.objects.all()
    return rows.exclude(security_level=0) if access.model_key(model_key) in access.PUBLISHED_MODELS else rows


def _look(facts, who, contact):
    """Everything one login is asked, recorded."""
    from apps.core.services.door import Actor, resolve_model
    from apps.core.services.record_serialize import visible_queryset
    client = sign_in(Client(), contact)
    actor = Actor(user=contact)
    for model in NAV:
        model_cls, model_key, _ = resolve_model(model)
        block = access.block_for(actor, model_key) or {}
        answer = client.get(f'/wcapi/{model}/', {'page_size': 1})
        stored = model_cls.objects.count()
        facts['lists'][who, model] = {
            'status': answer.status_code, 'rows': _rows(answer) if answer.status_code == 200 else None,
            'stored': stored, 'named': bool(block.get('view')), 'whole': not block.get('scope')}
        # One record's form: the record itself, and the definition the form is drawn from.
        # A Setting is stored under the registry's key (gl_journal), not Django's class name (gljournal).
        first = _published(model_cls, model_key).order_by('pk').values_list('pk', flat=True).first()
        record = client.get(f'/wcapi/{model}/{first}/') if first else None
        shown = ((record.json().get('data') or {}).get('record') or {}) if record is not None and record.status_code == 200 else {}
        definition = client.get('/wcapi/setting/', {'purpose': 'wc:model', 'parent_model': access.model_key(model)})
        data = (definition.json().get('data') or {}) if definition.status_code == 200 else {}
        found = data.get('records') or data.get('results') or []
        layout = ((found[0].get('config') or {}).get('layout') or {}) if found else {}
        facts['forms'][who, model] = {
            'asked': first, 'record': record.status_code if record is not None else None,
            'id': shown.get('id'), 'fields': sorted(name for name in shown if name != 'id'),
            'form': bool((layout.get('form') or {}).get('default')),          # where the form reads it (useDetailLayout.ts)
            'named': bool(block.get('view')),
            'whole': not block.get('scope')}
    # Every model the role's shipped access names, whole: no stored row is out of its reach.
    from apps.core.constants.model_registry import MODEL_REGISTRY
    out_of_reach = {}
    for meta in MODEL_REGISTRY.values():
        try:
            model_cls, model_key, _ = resolve_model(meta.key)
        except Exception:  # noqa: BLE001 - a registry entry with no model has no rows
            continue
        block = access.block_for(actor, model_key) or {}
        if not block.get('view') or block.get('scope'):
            continue
        kept = _published(model_cls, model_key)
        if model_key in OWNERS_OWN:                         # held to by its own test, below
            kept = kept.exclude(**{OWNERS_OWN[model_key]: [facts['owner']['id'], *facts['agent_levels']]})
        if any(f.name == 'is_active' for f in model_cls._meta.concrete_fields):
            kept = kept.filter(is_active=True)              # a record switched off is in no list, for anyone
        stored = kept.count()
        seen = visible_queryset(model_key, actor=actor)[1].filter(pk__in=kept.values('pk')).count()
        if seen < stored:
            out_of_reach[model_key] = f'{stored - seen} of {stored}'
    facts['out_of_reach'][who] = out_of_reach
    # Clone, on a demo order with lines whose own values the installed lists hold.
    from apps.transactions.models import Order
    order_id = (Order.objects.filter(lines__isnull=False).exclude(ship_via__gt='')
                .order_by('pk').values_list('pk', flat=True).first())
    before = Order.objects.count()
    cloned = _json(client, 'post', f'/wcapi/order/{order_id}/clone/')
    facts['clone'][who] = {'status': cloned.status_code, 'said': cloned.json().get('message', ''),
                           'may_create': bool((access.block_for(actor, 'order') or {}).get('create')),
                           'made': Order.objects.count() - before}
    return client


@pytest.fixture(scope='module')
def install(django_db_setup, django_db_blocker):
    from django.db import transaction
    from apps.core.models import Contact, Report, Setting
    from apps.core.services import data_set
    facts = {'owner': {}, 'lists': {}, 'forms': {}, 'clone': {}, 'out_of_reach': {}, 'cards': {}, 'filters': {}, 'made': {}}
    logins = {f'{name}_WC_{part}': f'{name.lower()}-{part.lower()}@agents.fake'      # init_instance_env's part of .env
              for name in ('ALICE', 'ANDI', 'ATHENA') for part in ('EMAIL', 'PASSWORD')}
    demo = override_settings(DATA_SET_KIND='demo', PORTAL_URL='http://localhost:5173', DEBUG=True, **logins)   # install.sh's demo .env
    with django_db_blocker.unblock(), demo, transaction.atomic():
        try:
            owner, said = _install()
            facts['load_said'] = said
            facts['owner'] = {'id': owner.pk, 'level': owner.security_level}
            facts['superusers'] = list(Contact.objects.filter(is_superuser=True).values_list('email', flat=True))
            facts['agent_levels'] = dict(Contact.objects.filter(role='agent', is_active=True, is_superuser=False)
                                         .values_list('pk', 'security_level'))
            facts['kind'] = (data_set.server_kind(), data_set.database_kind(), data_set.data_set_kind())
            owner_client = _look(facts, OWNER, owner)
            facts['system_info'] = owner_client.get('/wcapi/_system_info/').json()['data']['data_set']
            for role in ROLES:
                try:
                    person = _invited(owner_client, role)
                except AssertionError as refused:
                    facts['made'][role] = str(refused)[:500]
                    continue
                facts['made'][role] = (person.role, person.has_usable_password())
                _look(facts, role, person)
            cards = Setting.objects.get(purpose='wc:dd_card').config
            for name in sorted({name for board in cards['dashboards'].values() for row in board['rows'] for name in row}):
                card = cards['cards'].get(name) or {}
                if card.get('server_action') or not card.get('metrics'):
                    continue
                answer = _json(owner_client, 'post', '/wcapi/_manage/', {'action': 'dd_card_metrics', 'params': {
                    'model': card.get('model') or name, 'filters': card.get('filters') or {},
                    'metrics': card['metrics'], 'distribution': card.get('distribution')}})
                facts['cards'][name] = (answer.status_code, answer.json().get('message', ''))
            for model in PARTY_LISTS:
                facts['filters'][model] = owner_client.get(f'/wcapi/{model}/', {'display_name__icontains': 'a'}).status_code
            menus = {}
            for report in Report.objects.filter(is_active=True).exclude(output_type__in=('screen', 'search')):
                menus.setdefault((report.target_model, report.name), []).append(report.ida)
            facts['listed_twice'] = {f'{model}: {name}': idas for (model, name), idas in menus.items() if len(idas) > 1}
            from apps.sync.models.bundle import Bundle
            facts['bundles'] = {str(b.ida or b.pk): b.status for b in Bundle.objects.all()}
            from apps.core.services.door import resolve_model
            off_list = {}
            for model in ('order', 'quote'):
                listed = {o.get('value') for o in (Setting.objects.get(purpose='wc:model', parent_model=model)
                                                   .config.get('selectlists') or {}).get('ship_via') or []}
                rows = resolve_model(model)[0].objects.exclude(ship_via__isnull=True).exclude(ship_via='')
                off = sorted({r.ship_via for r in rows if r.ship_via not in listed})
                if off:
                    off_list[model] = off
            facts['off_list'] = off_list
        finally:
            transaction.set_rollback(True)
            access.clear_cache()
    access.clear_cache()
    return facts


# ── the install itself ───────────────────────────────────────────────────────────────────────

def test_the_demo_install_is_demo_without_another_step(install):
    """Defect 5: .env said demo, the company profile said nothing, and the data was treated as live."""
    assert install['kind'] == ('demo', 'demo', 'demo')
    assert install['system_info']['id'] == 'demo' and install['system_info']['is_demo'] is True


def test_the_demo_install_ends_with_an_owner_and_the_three_agent_logins(install):
    """2026-12-27: install.sh made the agent logins before the owner; one took contact 1, which the
    demo data holds, so nothing was loaded and no owner made."""
    assert install['superusers'] == ['owner@install.fake'], install['superusers']
    assert len(install['agent_levels']) == 3


@pytest.mark.parametrize('role', ROLES)
def test_the_owner_makes_a_login_for_each_role_by_invitation(install, role):
    assert install['made'][role] == (role, True), install['made'][role]


def test_no_shipped_bundle_loads_with_defects(install):
    assert install['bundles'] and 'defects' not in install['bundles'].values(), install['bundles']


# ── every login: the lists, a record form, clone ─────────────────────────────────────────────

@pytest.mark.parametrize('who, model', EVERY_LIST)
def test_every_list_in_the_navigation_opens_and_shows_the_rows_that_are_there(install, who, model):
    seen = install['lists'][who, model]
    assert seen['status'] == 200, seen
    if not seen['named'] and not access.is_open_read(model):
        assert seen['rows'] == 0, f'{who} is not named on {model} and reads {seen["rows"]} rows of it'     # empty, not refused
        return
    if seen['whole'] and seen['stored']:
        assert seen['rows'] > 0, f"{who} opens /{model} and sees none of its {seen['stored']} rows"


@pytest.mark.parametrize('who, model', EVERY_LIST)
def test_a_record_form_of_each_model_opens(install, who, model):
    """The record itself, not only the answer: a record a login may not see answers 200 with no record."""
    seen = install['forms'][who, model]
    if not seen['named'] and not access.is_open_read(model):
        assert (seen['id'], seen['fields']) == (None, []), f'{who} is not named on {model} and reads a record of it: {seen}'
        return
    assert seen['form'], f'{who}: "{model} has no form in its definition"'
    if seen['whole'] and seen['asked']:             # asked for none: the demo holds no record of this model
        assert (seen['record'], seen['id']) == (200, seen['asked']) and seen['fields'], seen


@pytest.mark.parametrize('who', LOGINS)
def test_clone_on_an_order(install, who):
    """Defect 3: Clone answered 403 for everyone, the owner included."""
    seen = install['clone'][who]
    if seen['may_create']:
        assert (seen['status'], seen['made']) == (200, 1), seen
    else:
        assert (seen['status'], seen['made']) == (403, 0), seen


@pytest.mark.parametrize('who', LOGINS)
def test_no_stored_row_is_out_of_reach_of_a_role_the_shipped_access_names(install, who):
    """Every model, not only the navigation's: where a role's shipped access names a model with no
    scope, the role reads every active row of it. The next row a seed, a migration or a loader
    writes at a level nobody reads is caught here, whatever table it is in (JPods-init, 2026-12-26)."""
    assert install['out_of_reach'][who] == {}


@pytest.mark.xfail(strict=True, reason=(
    "found by the walk above: add_owner makes the owner's contact past the save door (create_superuser), at level 0, so no "
    'employee reads it or its email. Comes off when the owner rules on it, and add_owner gives access.new_record_level'))
def test_the_owners_own_contact_is_seen_by_the_employees(install):
    assert install['owner']['level'] == access.new_record_level('contact')


@pytest.mark.xfail(strict=True, reason=(
    'the same defect: sync_agent_logins makes the three agent contacts past the save door (create_user), at level 0, so '
    'no employee reads them or their emails (fresh-setup.md, finding 7). Comes off with the ruling on the owner\'s own'))
def test_the_agent_logins_own_contacts_are_seen_by_the_employees(install):
    assert set(install['agent_levels'].values()) == {access.new_record_level('contact')}


# ── the owner's screens ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('card', _card_names())
def test_a_dashboard_card_answers(install, card):
    status, said = install['cards'][card]
    assert status == 200, said


@pytest.mark.parametrize('model', PARTY_LISTS)
def test_the_name_filter_of_a_party_list_answers(install, model):
    """Defect 7."""
    assert install['filters'][model] == 200


def test_the_report_menu_lists_each_form_once(install):
    assert install['listed_twice'] == {}


def test_every_demo_document_holds_values_its_shipped_lists_hold(install):
    """Cloning or saving such a document is refused with "Not on the order list yet"."""
    assert install['off_list'] == {}
