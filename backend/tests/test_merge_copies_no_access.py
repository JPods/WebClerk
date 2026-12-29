"""A merge copies no field that grants access or changes what a login may see, and is refused, naming the field,
where the two records disagree on one (second review of fix/s2-records, section A; its probes as assertions)."""
import json

import pytest
from django.contrib.auth.models import Group, Permission
from django.utils.crypto import get_random_string

from apps.communications.models import Email
from apps.core.models import Contact
from apps.core.services import record_dedup
from apps.core.services.door import Actor, Refused
from apps.orgs.models import Customer, OrgBase, Rep

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(record_dedup, 'DEDUP_JOURNAL_DIR', tmp_path)


@pytest.fixture
def admin(django_user_model):
    user = django_user_model.objects.create_user(
        email='adm@example.com', password=get_random_string(20), name_first='A', name_last='D')
    django_user_model.objects.filter(pk=user.pk).update(role='admin', is_staff=True, is_employee=True)
    user.refresh_from_db()
    return Actor(user=user)


def _merge(actor, model, winner, *losers):
    return record_dedup.merge_records(actor, model, winner.pk, [x.pk for x in losers])


def _refused(actor, model, winner, loser):
    """The refusal, with both records as they were."""
    rows = type(winner).objects.filter(pk__in=[winner.pk, loser.pk]).order_by('pk')
    before = list(rows.values())
    with pytest.raises(Refused) as caught:
        _merge(actor, model, winner, loser)
    assert list(rows.values()) == before
    assert (caught.value.status, caught.value.code) == (409, 'merge_access_differs')
    return caught.value


def _login(address, **fields):
    person = Contact(email=address, name_first='Pat', **fields)
    person.set_password(get_random_string(20))
    person.save()
    return person


ORG_FIELDS = ('customer_id', 'vendor_id', 'rep_id', 'manufacturer_id')
SAID = [('role', 'sales'), ('is_employee', True), ('is_staff', True), ('is_superuser', True), ('security_level', 4),
        *((name, 'an org') for name in ORG_FIELDS)]


@pytest.mark.parametrize('field, value', SAID)
def test_what_only_the_loser_holds_is_refused_by_name_and_not_filled(admin, field, value):
    Contact.objects.filter(pk=admin.user.pk).update(is_superuser=True)      # who may delete a superuser's contact
    admin.user.refresh_from_db()
    if field in ORG_FIELDS:
        value = OrgBase.objects.create(company='C', org_type=field[:-3]).pk
    winner = Contact.objects.create(name_first='Pat', role='customer')
    loser = Contact.objects.create(name_first='Pat', role='customer')
    Contact.objects.filter(pk=loser.pk).update(**{field: value})
    said = _refused(admin, 'contact', winner, loser)
    assert said.details['fields'] == [field] and field in said.message
    Contact.objects.filter(pk=winner.pk).update(**{field: value})           # a person settles it
    assert field not in _merge(admin, 'contact', winner, loser)['fields_updated']


def test_groups_and_permissions_are_compared_too(admin):
    winner, loser = [Contact.objects.create(name_first='Pat') for _ in 'WL']
    loser.groups.add(Group.objects.create(name='g'))
    loser.user_permissions.add(Permission.objects.first())
    assert _refused(admin, 'contact', winner, loser).details['fields'] == ['groups', 'user_permissions']


def test_the_reviewers_customer_login_does_not_become_an_employee(admin):
    winner = Contact.objects.create(name_first='Pat', role='customer')
    loser = Contact.objects.create(name_first='Pat', role='sales', is_employee=True, is_staff=True, security_level=4,
                                   customer=Customer.objects.create(company='C'))
    fields = _refused(admin, 'contact', winner, loser).details['fields']
    assert {'role', 'is_employee', 'is_staff', 'security_level', 'customer_id'} <= set(fields)


@pytest.mark.parametrize('ours, theirs', [(0, 1), (1, 0)])
def test_a_record_held_back_stays_at_its_level(admin, ours, theirs):
    winner, loser = [OrgBase.objects.create(company='Held', org_type='customer', security_level=n) for n in (ours, theirs)]
    said = _refused(admin, 'customer', winner, loser)
    assert said.details['fields'] == ['security_level'] and f'#{winner.pk}: {ours}, #{loser.pk}: {theirs}' in said.message


def test_the_rep_who_sees_a_customer_is_not_taken_from_the_loser(admin):
    rep = Rep.objects.create(company='R')
    winner, loser = Customer.objects.create(company='W'), Customer.objects.create(company='L', rep_id=rep.pk)
    assert _refused(admin, 'customer', winner, loser).details['fields'] == ['rep_id']


def test_what_the_loser_leaves_empty_is_no_disagreement(admin):
    org = Customer.objects.create(company='C')
    winner = Contact.objects.create(name_first='Pat', role='customer', customer=org)
    loser = Contact.objects.create(name_first='Pat', title='Buyer')         # role user: no role
    assert _merge(admin, 'contact', winner, loser)['merged'] == 1
    winner.refresh_from_db()
    assert (winner.role, winner.customer_id, winner.title) == ('customer', org.pk, 'Buyer')


# ── The sign-in ───────────────────────────────────────────────────────

def test_two_logins_are_not_made_one(admin):
    winner, loser = _login('one@example.com'), _login('two@example.com')
    said = _refused(admin, 'contact', winner, loser)
    assert said.details['fields'] == ['email'] and 'two@example.com' not in said.message
    Email.objects.get(contact=loser).delete()                               # it signs in no more
    out = _merge(admin, 'contact', winner, loser)
    assert 'password' in out['not_carried'][0]['fields']
    kept, was = Contact.objects.get(pk=winner.pk), winner.password
    assert (kept.email, kept.password) == ('one@example.com', was)


@pytest.mark.parametrize('signs_in', [True, False])
def test_a_winner_with_no_address_takes_none(admin, signs_in):
    winner = Contact.objects.create(name_first='Pat', role='customer')
    loser = Contact.objects.create(name_first='Pat', role='customer', email='pat@example.com')
    if signs_in:
        winner.set_password(get_random_string(20))
        winner.save()
    assert 'make the one with the address the winner' in _refused(admin, 'contact', winner, loser).message


def test_another_address_moves_as_a_record_and_the_login_stays(admin):
    winner, loser = _login('one@example.com'), Contact.objects.create(name_first='Pat', email='two@example.com', title='Buyer')
    out = _merge(admin, 'contact', winner, loser)
    winner.refresh_from_db()
    assert winner.email == 'one@example.com'
    assert set(Email.objects.filter(contact=winner).values_list('email', flat=True)) == {'one@example.com', 'two@example.com'}
    assert out['not_carried'] == [{'id': loser.pk, 'fields': ['email']}]


def test_a_login_left_without_an_address_takes_none_from_a_merge(admin):
    """Its other Email record is not its sign-in address (Q812), so it has none and would take the loser's."""
    winner = _login('one@example.com')
    Email.objects.create(contact=winner, email='spare@example.com')
    Email.objects.get(email='one@example.com').delete()
    winner.refresh_from_db()
    assert not winner.email
    loser = Contact.objects.create(name_first='Pat', email='two@example.com')
    assert 'has none and would take the address' in _refused(admin, 'contact', winner, loser).message


# ── The answer, and the list ──────────────────────────────────────────

def test_the_answer_names_what_each_loser_had_and_the_winner_has_not(admin):
    winner = Customer.objects.create(company='Acme', price_level='retail')
    one = Customer.objects.create(company='Acme Inc', price_level='wholesale', attention='Pat')
    two = Customer.objects.create(company='Acme', price_level='retail')
    out = _merge(admin, 'customer', winner, one, two)
    said = {row['id']: row['fields'] for row in out['not_carried']}
    assert {'company', 'price_level'} <= set(said[one.pk]) and 'attention' not in said[one.pk]
    assert not {'company', 'price_level'} & set(said[two.pk])
    assert 'wholesale' not in json.dumps(out)


def test_the_list_holds_every_field_the_door_guards_on_a_contact():
    from apps.core.views import save_view
    for guarded in (save_view._CONTACT_AUTHORITY_FIELDS, save_view._CONTACT_SCOPE_FIELDS, save_view._CONTACT_LOGIN_FIELDS,
                    save_view._CONTACT_SUPERUSER_FIELDS, save_view.CONTACT_TICK_BOXES):
        assert set(guarded) <= set(save_view.ACCESS_FIELDS)
