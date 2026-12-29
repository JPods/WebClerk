"""Whoever moves a login address can ask "Forgot password?" for the new one and sign in as that
contact. So every path that moves the login of a superuser's or an admin's contact asks one rule
(save_view.login_address_denial): the contact's own email, and a save or delete of the Email
record the login follows (review of fix/w9, change 2; Q654: escalation stays closed).

Before this the contact's own email was guarded and its Email record was not: any login whose
role may edit Email records moved a superuser's login address with one save."""
import uuid

import pytest
from rest_framework.test import APIClient

from django.db import transaction

from apps.communications.models import Email
from apps.core.models import Contact
from apps.core.services.door import Actor, Refused, acts
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


def _person(role, **fields):
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _boss():
    return _person('admin', is_superuser=True, is_staff=True)


def _as(who):
    return sign_in(APIClient(), who)


def _login_record(contact):
    """The Email record the contact's login follows, readable as one entered in the email card."""
    record = Email.objects.get(pk=Contact.objects.get(pk=contact.pk).email_id)
    Email.objects.filter(pk=record.pk).update(security_level=1)
    return record


def _login(contact):
    return Contact.objects.values_list('email', flat=True).get(pk=contact.pk)


def _refused(answer):
    assert answer.status_code == 403 and 'login_address_guard' in str(answer.content), answer.content


def test_the_rule_is_one_function():
    from apps.core.views.save_view import login_address_denial
    boss, admin, agent, sales, customer = _boss(), _person('admin'), _person('agent'), _person('sales'), _person('customer')
    assert login_address_denial(boss, _boss()) == ''
    for who in (admin, agent, sales, customer, None):
        assert 'superuser' in login_address_denial(who, boss)
    assert login_address_denial(boss, admin) == '' and login_address_denial(_person('admin'), admin) == ''
    for who in (agent, sales, customer, None):
        assert 'admin' in login_address_denial(who, admin)
    # everyone else's login address: staff (Bill, 2026-12-25, Q659: "staff. If we make it admin,
    # users will assign everyone admin"), and nobody from outside the company but the person
    for who in (boss, admin, sales, _person('warehouse'), _person('support'), _person('accounting')):
        assert login_address_denial(who, customer) == ''
    for who in (sales, _person('warehouse')):          # one of our own, invited or not: an admin's (Q812)
        assert 'ask an admin' in login_address_denial(who, _person('production'))
    assert login_address_denial(admin, _person('production')) == ''
    # an agent's login, marked or not, is an admin's to change, and not its own
    for who in (sales, customer, agent, None):
        assert "agent's login" in login_address_denial(who, agent)
    assert login_address_denial(boss, agent) == '' and login_address_denial(admin, agent) == ''
    for role in ('customer', 'buyer', 'vendor', 'manufacturer', 'assignee', 'rep', 'agent', 'user'):
        outsider = _person(role)
        assert 'staff' in login_address_denial(outsider, customer), role
        assert 'ask an admin' in login_address_denial(outsider, sales), role
        assert (login_address_denial(outsider, outsider) == '') == (role != 'agent'), role          # their own


@pytest.mark.parametrize('actor_role, target', [('admin', 'superuser'), ('agent', 'superuser'), ('agent', 'admin')])
def test_the_email_record_of_a_higher_login_is_not_retyped_rehomed_or_deleted(actor_role, target):
    owner = _boss() if target == 'superuser' else _person('admin')
    address, record = owner.email, _login_record(owner)
    other = _person('customer')
    client = _as(_person(actor_role))
    _refused(client.put(f'/wcapi/email/{record.pk}/', {'email': 'elsewhere@example.com'}, format='json'))
    _refused(client.put(f'/wcapi/email/{record.pk}/', {'email': {'mode': 'update', 'value': 'elsewhere@example.com'}},
                        format='json'))
    _refused(client.put(f'/wcapi/email/{record.pk}/', {'contact_id': other.pk}, format='json'))
    gone = client.delete(f'/wcapi/email/{record.pk}/')
    if actor_role == 'agent':             # the agent role deletes no Email record at all
        assert gone.status_code == 403 and 'delete_not_permitted' in str(gone.content), gone.content
    else:
        _refused(gone)
    assert _login(owner) == address
    assert Email.objects.filter(pk=record.pk, contact_id=owner.pk, email=address).exists()
    # what does not move the login is ordinary work
    assert client.put(f'/wcapi/email/{record.pk}/', {'name': 'office'}, format='json').status_code == 200


def test_nobody_below_adds_the_first_address_of_a_higher_login():
    """A contact with no address yet takes its first Email record as its login."""
    boss = Contact.objects.create(email=None, role='admin', is_superuser=True, is_staff=True, name_first='Bo')
    admin = _person('admin')
    client = _as(admin)
    made = client.post('/wcapi/email/', {}, format='json')
    assert made.status_code == 200, made.content
    _refused(client.put(f"/wcapi/email/{made.json()['data']['id']}/",
                        {'contact_id': boss.pk, 'email': 'first@example.com'}, format='json'))
    assert _login(boss) is None and not Email.objects.filter(contact_id=boss.pk).exists()


def test_a_superuser_moves_any_login_and_an_admin_moves_an_admins():
    boss, admin = _boss(), _person('admin')
    for who, owner in ((_boss(), boss), (_person('admin'), admin), (_boss(), admin)):
        record = _login_record(owner)
        new = f'moved-{uuid.uuid4().hex[:8]}@example.com'
        saved = _as(who).put(f'/wcapi/email/{record.pk}/', {'email': new}, format='json')
        assert saved.status_code == 200, saved.content
        assert _login(owner) == new


def test_the_contacts_own_email_asks_the_same_rule():
    from apps.core.views.save_view import login_address_denial
    boss, admin = _boss(), _person('admin')
    refused = _as(admin).put(f'/wcapi/contact/{boss.pk}/', {'email': 'elsewhere@example.com'}, format='json')
    assert refused.status_code == 403 and login_address_denial(admin, boss) in refused.json()['message']
    assert _login(boss) == boss.email
    assert _as(admin).put(f'/wcapi/contact/{boss.pk}/', {'email': boss.email, 'title': 'Owner'},
                          format='json').status_code == 200       # the stored address sent back is no write


def test_the_signal_refuses_whoever_is_acting_and_fails_the_write():
    """A write that reaches the record without the door's hook (a _manage action, a service) is
    judged by who is acting; it is refused, not skipped, so the record and the login stay."""
    boss, admin = _boss(), _person('admin')
    record, address = _login_record(boss), boss.email

    @acts
    def retype(actor):
        record.email = 'elsewhere@example.com'
        record.save()

    @acts
    def remove(actor):
        Email.objects.get(pk=record.pk).delete()

    for write in (retype, remove):
        with pytest.raises(Refused) as refused:
            with transaction.atomic():
                write(Actor(user=admin, kind='user'))
        assert refused.value.status == 403 and refused.value.code == 'login_address_guard'
    assert _login(boss) == address and Email.objects.filter(pk=record.pk, email=address).exists()
    retype(Actor.system())                      # our own code, and a superuser, may
    assert _login(boss) == 'elsewhere@example.com'


def _shipped_roles():
    """The role data an installation ships with (settings-bundle.json), for contact and email."""
    import json
    import pathlib
    from apps.core.models import Setting
    from apps.core.services import access
    bundle = json.loads((pathlib.Path(__file__).resolve().parent.parent / 'settings-bundle.json').read_text())
    for shipped in bundle['settings']:
        if shipped.get('purpose') == 'wc:model' and shipped.get('parent_model') in ('contact', 'email'):
            setting = Setting.objects.get(purpose='wc:model', parent_model=shipped['parent_model'])
            setting.config = {**(setting.config or {}), 'access': shipped['config']['access']}
            setting._setting_create_authorized = True
            setting.save()
    access.clear_cache()


@pytest.fixture
def shipped_roles(db):
    from apps.core.services import access
    _shipped_roles()
    yield
    access.clear_cache()


def test_a_sales_login_corrects_a_customers_login_address(shipped_roles):
    """Q659: ordinary work stays ordinary. Staff correct the address in the email card."""
    customer = _person('customer')
    record = _login_record(customer)
    saved = _as(_person('sales')).put(f'/wcapi/email/{record.pk}/', {'email': 'corrected@example.com'}, format='json')
    assert saved.status_code == 200, saved.content
    assert _login(customer) == 'corrected@example.com'


@pytest.mark.parametrize('role', ['customer', 'buyer', 'vendor', 'manufacturer', 'assignee', 'rep', 'agent'])
def test_nobody_from_outside_the_company_moves_another_contacts_login_address(shipped_roles, role):
    """Q659: customer, vendor, rep, agent and the portal roles are not staff."""
    outsider, customer, clerk = _person(role), _person('customer'), _person('warehouse')
    client = _as(outsider)
    for owner in (customer, clerk):
        address, record = owner.email, _login_record(owner)
        by_record = client.put(f'/wcapi/email/{record.pk}/', {'email': 'elsewhere@example.com'}, format='json')
        by_contact = client.put(f'/wcapi/contact/{owner.pk}/', {'email': 'elsewhere@example.com'}, format='json')
        rehomed = client.put(f'/wcapi/email/{record.pk}/', {'contact_id': outsider.pk}, format='json')
        removed = client.delete(f'/wcapi/email/{record.pk}/')
        for answer in (by_record, by_contact, rehomed, removed):
            assert answer.status_code in (403, 404), (role, answer.content)
        assert _login(owner) == address
        assert Email.objects.filter(pk=record.pk, contact_id=owner.pk, email=address).exists()
        if role == 'agent':         # the agent role does edit Email records: the rule is what stops it
            assert 'login_address_guard' in str(by_record.content)


def _add_address(who, owner):
    client = _as(who)
    made = client.post('/wcapi/email/', {}, format='json')
    assert made.status_code == 200, made.content
    rid = made.json()['data']['id']
    return rid, client.put(f'/wcapi/email/{rid}/', {'contact_id': owner.pk,
                                                    'email': f'second-{uuid.uuid4().hex[:8]}@example.com'}, format='json')


@pytest.mark.parametrize('actor_role, target', [('sales', 'superuser'), ('agent', 'superuser'), ('admin', 'superuser'),
                                                ('sales', 'admin'), ('agent', 'admin')])
def test_no_second_address_is_put_on_a_higher_login_by_anyone_below(shipped_roles, actor_role, target):
    """Re-review, change A: a second address was let through because it moved no login that day;
    when the owner later deleted the first, the login went to the planted one."""
    owner = _boss() if target == 'superuser' else _person('admin')
    first = _login_record(owner)
    rid, answer = _add_address(_person(actor_role), owner)
    _refused(answer)
    assert list(Email.objects.filter(contact_id=owner.pk).values_list('pk', flat=True)) == [first.pk]
    # a record the contact owns that is not its login is not retyped either
    spare = Email.objects.create(contact_id=owner.pk, email=f'spare-{uuid.uuid4().hex[:8]}@example.com', security_level=1)
    _refused(_as(_person(actor_role)).put(f'/wcapi/email/{spare.pk}/', {'email': 'elsewhere@example.com'}, format='json'))
    assert _login(owner) == owner.email


def test_staff_still_add_a_second_address_to_a_customer_and_a_superuser_to_a_superuser(shipped_roles):
    customer, boss = _person('customer'), _boss()
    _rid, answer = _add_address(_person('sales'), customer)
    assert answer.status_code == 200, answer.content
    _rid, answer = _add_address(_boss(), boss)
    assert answer.status_code == 200, answer.content
    assert Email.objects.filter(contact_id=customer.pk).count() == 2 and _login(customer) == customer.email


def test_an_agent_gives_a_first_address_to_a_contact_that_is_nobodys_login_yet(shipped_roles):
    """Re-review, change C: an agent could make a contact over HTTP and then give it no address."""
    agent = _person('agent')
    made = _as(agent).post('/wcapi/contact/', {}, format='json')
    assert made.status_code == 200, made.content
    fresh = Contact.objects.get(pk=made.json()['data']['id'])
    assert not fresh.email
    _rid, answer = _add_address(agent, fresh)
    assert answer.status_code == 200, answer.content
    assert _login(fresh)
    # once it is a login the agent moves it no further, and a staff contact was never open to it
    _refused(_as(agent).put(f'/wcapi/email/{_login_record(fresh).pk}/', {'email': 'elsewhere@example.com'}, format='json'))
    clerk = Contact.objects.create(email=None, role='warehouse', name_first='Cy', security_level=1)
    _refused(_add_address(agent, clerk)[1])
    had_password = Contact.objects.create(email=None, role='customer', name_first='Di', security_level=1)
    had_password.set_password(uuid.uuid4().hex)
    had_password.save()
    _refused(_add_address(agent, had_password)[1])


def _typed_on_the_contact(role):
    """A contact whose address was typed on the contact form: its Email record is made by the
    contact's own save and left at the level that gave it."""
    made = Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, security_level=1)
    return made, Email.objects.get(pk=Contact.objects.get(pk=made.pk).email_id)


@pytest.mark.parametrize('staff', ['sales', 'warehouse', 'support', 'accounting', 'production'])
def test_staff_correct_an_address_typed_on_the_contact_by_both_roads(shipped_roles, staff):
    """Q659, re-review change D: sales got 404 on the email card (the record was hidden at level 0)
    and 403 on the contact's own email, so only an admin could correct a customer's address."""
    client = _as(_person(staff))
    for role in ('customer', 'vendor'):
        person, record = _typed_on_the_contact(role)
        by_card = client.put(f'/wcapi/email/{record.pk}/', {'email': f'card-{uuid.uuid4().hex[:8]}@example.com'}, format='json')
        assert by_card.status_code == 200, (role, by_card.content)
        assert _login(person).startswith('card-')
        new = f'form-{uuid.uuid4().hex[:8]}@example.com'
        by_contact = client.put(f'/wcapi/contact/{person.pk}/', {'email': new}, format='json')
        assert by_contact.status_code == 200, (role, by_contact.content)
        assert _login(person) == new


def test_the_contact_road_stays_shut_on_a_higher_login_and_to_outside_roles(shipped_roles):
    boss, admin, customer = _boss(), _person('admin'), _person('customer')
    Contact.objects.filter(pk__in=[boss.pk, admin.pk, customer.pk]).update(security_level=1)
    for who, owner in ((_person('sales'), boss), (_person('sales'), admin), (_person('admin'), boss),
                       (_person('agent'), customer), (_person('agent'), admin)):
        refused = _as(who).put(f'/wcapi/contact/{owner.pk}/', {'email': 'elsewhere@example.com'}, format='json')
        assert refused.status_code == 403 and 'contact_account_guard' in str(refused.content), (who.role, refused.content)
        assert _login(owner) == owner.email
    # and nobody but the person types a password on another contact, as before
    assert _as(_person('sales')).put(f'/wcapi/contact/{customer.pk}/', {'password': uuid.uuid4().hex},
                                     format='json').status_code == 403


def test_no_agent_gives_an_address_to_a_customers_person_and_nobody_outside_to_a_staff_flagged_contact(shipped_roles):
    """Review of changes A to D, finding 1: the first-address exception also let an agent or a rep
    give an address to a customer's person who had none, and so reach that person's portal login.
    Bill, 2026-12-26 (Q678, "yes they may"): a rep may, for its own customer's person; what that
    address may open is held in test_a_rep_gives_a_missing_address.py."""
    from apps.orgs.models import Customer, Rep
    rep_org = Rep.objects.create(company='Northern Reps')
    customer = Customer.objects.create(company='Riverside', rep_id=rep_org.pk)
    rep = _person('rep', rep_id=rep_org.pk, security_level=1)
    agent = _person('agent')
    standing = Contact.objects.create(email=None, role='customer', name_first='Ola', customer_id=customer.pk,
                                      security_level=1)
    flagged = Contact.objects.create(email=None, role='user', name_first='Kit', is_staff=True, security_level=1)
    for who, owners in ((agent, (standing, flagged)), (rep, (flagged,))):
        for owner in owners:
            by_contact = _as(who).put(f'/wcapi/contact/{owner.pk}/', {'email': 'given@example.com'}, format='json')
            assert by_contact.status_code in (403, 404), (who.role, owner.name_first, by_contact.content)
            assert _login(owner) is None
    for owner in (standing, flagged):
        _refused(_add_address(agent, owner)[1])
        assert _login(owner) is None and not Email.objects.filter(contact_id=owner.pk).exists()
    from apps.core.views.save_view import login_address_denial
    assert login_address_denial(agent, standing) and login_address_denial(agent, flagged)
    assert login_address_denial(rep, flagged) and login_address_denial(rep, standing) == ''
    assert login_address_denial(rep, standing, a_file=True), 'a file gets no more than before'
    another = Customer.objects.create(company='Lakeside')
    standing.customer_id = another.pk
    standing.save()
    assert login_address_denial(rep, standing), 'not the rep\'s customer'
    assert login_address_denial(_person('sales'), standing) == ''            # staff still do (Q659)


def test_whoever_promotes_a_contact_is_shown_its_other_addresses(shipped_roles):
    """Review of changes A to D, finding 2: an address sales added to a warehouse contact becomes
    an admin's login after a promotion and a deletion; the promotion now names it."""
    clerk = _person('warehouse', security_level=1)
    _rid, added = _add_address(_person('sales'), clerk)
    assert added.status_code == 200, added.content
    planted = Email.objects.filter(contact_id=clerk.pk).exclude(pk=Contact.objects.get(pk=clerk.pk).email_id).get().email
    promoted = _as(_person('admin')).put(f'/wcapi/contact/{clerk.pk}/', {'role': 'admin'}, format='json')
    assert promoted.status_code == 200, promoted.content
    assert planted in str(promoted.content) and 'other email address' in str(promoted.content)
    # nothing to show, nothing said
    plain = _person('sales', security_level=1)
    assert 'other email address' not in str(_as(_person('admin')).put(f'/wcapi/contact/{plain.pk}/', {'role': 'admin'},
                                                                   format='json').content)


def test_an_address_in_use_gets_the_cards_answer_on_the_contact_road(shipped_roles):
    """Review of changes A to D, finding 3: the contact road answered 400 integrity_error with the
    constraint name; the card answers 409 email_in_use and names the contact that has it."""
    one, other = _person('customer', security_level=1), _person('customer', security_level=1)
    for typed in (other.email, other.email.upper()):         # as stored (the database's own refusal), and not
        answer = _as(_person('sales')).put(f'/wcapi/contact/{one.pk}/', {'email': typed}, format='json')
        assert answer.status_code == 409 and 'email_in_use' in str(answer.content), answer.content
        assert answer.json()['error']['details']['contact_id'] == other.pk
        assert 'constraint' not in str(answer.content).lower() and _login(one) == one.email


@pytest.mark.parametrize('which', ['login', 'second'])
def test_an_address_in_use_names_its_contact_only_to_a_caller_who_could_read_that_contact(shipped_roles, which):
    """Final review 5: a portal customer changing their own address to one another contact has,
    its login or a second address, was answered with that contact's number, in the message and
    in the details. They are told the address cannot be used, and no more; staff still get the
    number, which the email card opens."""
    from apps.orgs.models import Customer
    mine, theirs = (Customer.objects.create(company=name, security_level=1) for name in ('My Company', 'Another Company'))
    me = _person('customer', security_level=1, customer_id=mine.pk)
    other = _person('customer', security_level=1, customer_id=theirs.pk)
    typed = other.email
    if which == 'second':
        typed = f'second-{uuid.uuid4().hex[:8]}@example.com'
        Email.objects.create(contact=other, email=typed)
    assert _as(me).get(f'/wcapi/contact/{other.pk}/').json()['data']['record'] is None   # not theirs to read

    answer = _as(me).put(f'/wcapi/contact/{me.pk}/', {'email': typed.upper()}, format='json')

    assert answer.status_code == 409 and answer.json()['error']['code'] == 'email_in_use', answer.content
    assert answer.json()['error']['details'] == {'field': 'email', 'email': typed.upper()}
    assert str(other.pk) not in answer.json()['message'] and 'cannot be used here' in answer.json()['message']
    assert _login(me) == me.email
    # their own email card, the other road to the same refusal
    mine = Email.objects.get(contact_id=me.pk)
    card = _as(me).put(f'/wcapi/email/{mine.pk}/', {'email': typed}, format='json')
    assert card.status_code in (403, 404, 409), card.content                  # whatever their role may do there,
    assert 'contact_id' not in str(card.content) and f'#{other.pk}' not in str(card.content)   # no number
    staff = _as(_person('sales')).put(f'/wcapi/contact/{me.pk}/', {'email': typed}, format='json')
    assert staff.status_code == 409 and staff.json()['error']['details']['contact_id'] == other.pk


def test_an_unowned_record_a_contact_claims_becomes_as_visible_as_the_contact(shipped_roles):
    """Review of changes A to D, finding 4: claimed at level 0 it stayed hidden from staff (404)."""
    address = f'unowned-{uuid.uuid4().hex[:8]}@example.com'
    record = Email.objects.create(email=address, security_level=0)
    person = Contact.objects.create(email=address, role='customer', security_level=1)
    record.refresh_from_db()
    assert record.contact_id == person.pk and record.security_level == 1
    seen = _as(_person('sales')).put(f'/wcapi/email/{record.pk}/', {'name': 'office'}, format='json')
    assert seen.status_code == 200, seen.content
