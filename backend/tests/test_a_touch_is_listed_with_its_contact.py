"""A logged touch is found again: its record lists it, and the touch list shows who and when (browser pass m29,
defect 39).

Two things were wrong, both older than the touch dialog's contact search (fix/m28):
- A customer's and a contact's TOUCHES panel listed only the parent's refs.links.touch, while the touch dialog
  files a touch by the touch's own fields (contact_id; org_model, org_id) and the badge counts by them. The panel
  now reads by those fields (frontend utils/touchesOf, touchesPanelListsTheRecordsTouches.test.tsx); here: the two
  reads it sends answer the record's own touches, to a role that may read touches and to no other.
- The shipped touch list had the columns ida, purpose, name, status, contact, type, comments.process: a row read
  "58 New". It is now ida, attention, channel, direction, subject, purpose, dt_created, status, in layouts.json and
  the three packages, and core 0135 carries it to an installed definition that still has the list as shipped.
"""
import copy
import json
from importlib import import_module
from pathlib import Path

import pytest
from rest_framework.test import APIClient

from apps.communications.models import Touch
from apps.core.models import Contact
from apps.orgs.models import OrgBase
from tests.command_roles import login, rep_of, shipped_access  # noqa: F401  (a fixture)

BACKEND = Path(__file__).resolve().parent.parent
PACKAGES = ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json')
LIST = ['ida', 'attention', 'channel', 'direction', 'subject', 'purpose', 'dt_created', 'status']
BEFORE = ['ida', 'purpose', 'name', 'status', 'contact', 'type', 'comments.process']


def _shipped(package):
    if package == 'layouts.json':
        from apps.core.layouts import designed
        return designed()['touch']
    held = [s for s in json.loads((BACKEND / package).read_text())['settings']
            if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'touch']
    assert len(held) == 1
    return held[0]['config']['layout']


# ── the shipped list ──────────────────────────────────────────────────

@pytest.mark.parametrize('package', (*PACKAGES, 'layouts.json'))
def test_the_shipped_touch_list_shows_who_what_why_and_when(package):
    columns = _shipped(package)['list']['default']['columns']
    assert [c['field'] for c in columns] == LIST
    assert columns[0]['field'] == 'ida' and not {'id', 'uuid'} & {c['field'] for c in columns}
    assert all(c['label'] == c['field'] and c['label'] == c['label'].lower() for c in columns)     # the leaf's name
    assert all(isinstance(c['width'], int) and c['width'] > 0 and c['visible'] is True for c in columns)   # fixed widths


def test_every_column_is_a_field_a_touch_has_and_a_role_that_reads_touches_views():
    from apps.core.services.field_leaves import model_leaves
    fields = {f.name for f in Touch._meta.concrete_fields}
    assert set(LIST) <= fields and set(LIST) <= set(model_leaves('touch')['leaves'])
    access = next(s for s in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']
                  if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'touch')['config']['access']
    for role, lists in access['roles'].items():
        view = lists.get('view') or []
        viewed = set().union(*(access['sets'][name[1:]] if name.startswith('@') else [name] for name in view))
        assert set(LIST) <= viewed, role


def test_the_migration_holds_the_list_the_packages_ship():
    migration = import_module('apps.core.migrations.0135_the_touch_list_shows_who_and_when')
    assert migration.SHIPPED_NOW == _shipped('init-bundle.json')['list']['default']['columns']
    assert [c['field'] for c in migration.SHIPPED_BEFORE] == BEFORE
    assert [c['label'] for c in migration.SHIPPED_BEFORE][-1] == '.process'


# ── an installation that is running ───────────────────────────────────

@pytest.mark.django_db
def test_an_installed_list_as_shipped_before_is_replaced_and_a_changed_one_is_left_and_printed(capsys):
    from django.apps import apps
    from apps.core.models import Setting
    migration = import_module('apps.core.migrations.0135_the_touch_list_shows_who_and_when')

    def stored():
        rows = list(Setting.objects.filter(purpose='wc:model', parent_model='touch').order_by('pk'))
        assert len(rows) == 1                     # one definition of a model
        return rows[0]

    def install(columns):
        config = copy.deepcopy(stored().config or {})
        config.setdefault('layout', {}).setdefault('list', {})['default'] = {
            'form': 'default', 'detail': 'default', 'columns': copy.deepcopy(columns)}
        Setting.objects.filter(pk=stored().pk).update(config=config)

    def listed():
        return stored().config['layout']['list']['default']['columns']

    install(migration.SHIPPED_BEFORE)
    panel, form = copy.deepcopy(stored().config['layout'].get('panel')), copy.deepcopy(stored().config['layout'].get('form'))
    migration.show_who_and_when(apps, None)
    assert listed() == migration.SHIPPED_NOW
    assert stored().config['layout'].get('panel') == panel and stored().config['layout'].get('form') == form
    assert 'the list now shows attention, channel, direction, subject, purpose, dt_created and status' in capsys.readouterr().out

    migration.show_who_and_when(apps, None)                                    # a second run
    assert listed() == migration.SHIPPED_NOW and capsys.readouterr().out == ''

    own = [{'field': 'ida', 'label': 'ida', 'width': 100, 'visible': True},
           {'field': 'subject', 'label': 'subject', 'width': 300, 'visible': True}]
    install(own)                                                                # a company's own columns
    migration.show_who_and_when(apps, None)
    assert listed() == own
    assert "its list is the company's own, left as it is: ['ida', 'subject']" in capsys.readouterr().out

    widened = copy.deepcopy(migration.SHIPPED_BEFORE)
    widened[1]['width'] = 260                                                   # the shipped columns, one width its own
    install(widened)
    migration.show_who_and_when(apps, None)
    assert listed() == widened and "the company's own" in capsys.readouterr().out

    config = copy.deepcopy(stored().config)
    del config['layout']['list']                                                # no list at all: nothing to do
    Setting.objects.filter(pk=stored().pk).update(config=config)
    migration.show_who_and_when(apps, None)
    assert 'list' not in stored().config['layout'] and capsys.readouterr().out == ''


# ── the reads the TOUCHES panel sends ─────────────────────────────────

def _logged(client, **values):
    """As the touch dialog does it: new makes an empty touch, then its values are put."""
    made = client.post('/wcapi/touch/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    touch = Touch.objects.get(pk=(made.json().get('data') or made.json())['id'])
    answer = client.put(f'/wcapi/touch/{touch.pk}/', {'version': touch.version, **values}, format='json')
    assert answer.status_code == 200, answer.content
    touch.refresh_from_db()
    return touch


def _rows(client, **asked):
    got = client.get('/wcapi/touch/', {**asked, 'limit': 500})
    body = got.json()
    return got.status_code, (body.get('data') or body).get('results') if got.status_code == 200 else body


@pytest.fixture
def riverside(db):
    customer = OrgBase.objects.create(security_level=1, company='Riverside', org_type='customer', is_active=True)
    other = OrgBase.objects.create(security_level=1, company='Hillcrest', org_type='customer', is_active=True)
    cal = Contact.objects.create(name_first='Cal', name_last='Customer', attention='Cal Customer', security_level=1,
                                 customer_id=customer.pk)
    parker = Contact.objects.create(name_first='Parker', name_last='Irving', attention='Parker Irving',
                                    security_level=1, customer_id=other.pk)
    return customer, other, cal, parker


@pytest.mark.django_db
def test_a_touch_logged_on_a_customer_with_another_contact_chosen_is_read_for_both(shipped_access, riverside):  # noqa: F811
    """The walk's steps (N20): the dialog opened on a customer, a contact of another customer chosen, Log Only."""
    customer, other, cal, parker = riverside
    _person, client = login('accounting')
    touch = _logged(client, channel='call', direction='out', subject='Called about the order',
                    contact_id=parker.pk, org_id=customer.pk, org_model='customer')
    elsewhere = _logged(client, channel='email', subject='Another matter', contact_id=cal.pk,
                        org_id=other.pk, org_model='customer')
    customer.refresh_from_db()
    assert not ((customer.refs or {}).get('links') or {}).get('touch')        # no link names it: the fields do

    status, rows = _rows(client, org_id=customer.pk, org_model='customer')     # the customer's panel
    assert status == 200 and [r['id'] for r in rows] == [touch.pk]
    row = rows[0]
    assert (row['attention'], row['channel'], row['direction'], row['subject']) == \
        ('Parker Irving', 'call', 'out', 'Called about the order')
    assert row['dt_created'] and row['ida'] and 'status' in row and 'purpose' in row      # the list's columns

    status, rows = _rows(client, contact_id=parker.pk)                         # the chosen contact's panel
    assert status == 200 and [r['id'] for r in rows] == [touch.pk]
    status, rows = _rows(client, contact_id=cal.pk)
    assert status == 200 and [r['id'] for r in rows] == [elsewhere.pk]
    status, rows = _rows(client, org_id=customer.pk, org_model='vendor')       # the same number, another kind of org
    assert status == 200 and rows == []


@pytest.mark.django_db
def test_a_touch_with_no_org_sent_is_filed_under_its_contacts_customer_and_read_there(shipped_access, riverside):  # noqa: F811
    """The compact form sends no record: the server files the touch under the chosen contact's own customer."""
    _customer, other, _cal, parker = riverside
    _person, client = login('accounting')
    touch = _logged(client, channel='call', subject='Compact', contact_id=parker.pk)
    assert (touch.org_model, touch.org_id) == ('customer', other.pk)
    assert [r['id'] for r in _rows(client, org_id=other.pk, org_model='customer')[1]] == [touch.pk]


@pytest.mark.django_db
def test_a_rep_is_given_no_touch_by_either_read(shipped_access, riverside):  # noqa: F811
    """The panel's reads go through the one read channel: a role that does not read touches reads none this way."""
    customer, _other, _cal, parker = riverside
    _logged(login('accounting')[1], channel='call', subject='Private', contact_id=parker.pk,
            org_id=customer.pk, org_model='customer')
    _rep, client = rep_of(customer)
    for asked in ({'org_id': customer.pk, 'org_model': 'customer'}, {'contact_id': parker.pk}):
        status, rows = _rows(client, **asked)
        assert status in (400, 403) or rows == [], (asked, status, rows)
        assert 'Private' not in json.dumps(rows)
