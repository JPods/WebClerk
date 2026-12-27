"""A new employee's first login is an admin's invitation (Bill, 2026-12-25, Q649: "the admin
enters name, email and role; the person sets a password from the link").

The admin makes the contact through the door and runs contact~invite on it. Who may give which
role, what the command answers when no mail Connection exists, and how a link dies (used,
expired, replaced, withdrawn) are held here."""
import datetime
import re
import secrets
import uuid

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import invitation
from apps.sync.models import Connection
from apps.sync.services import connections as conns
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-staff-invitation'}}
    from django.core.cache import cache
    cache.clear()


@pytest.fixture
def mail_set_up(db):
    conn = Connection(type='api', status='active', name='Outbound mail', config={'channel': 'smtp'})
    conns.set_credentials(conn, {'username': 'mail@example.test', 'password': uuid.uuid4().hex})
    conn.save()
    return conn


def _person(role, **fields):
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _as(who):
    return sign_in(APIClient(), who)


def _make(admin, role='sales'):
    """As the contact form does: new, then the first save with name, email and role."""
    client = _as(admin)
    made = client.post('/wcapi/contact/', {}, format='json')
    assert made.status_code == 200, made.content
    rid = made.json()['data']['id']
    saved = client.put(f'/wcapi/contact/{rid}/', {'name_first': 'Pat', 'name_last': 'Lee', 'role': role,
                                                  'email': f'pat-{uuid.uuid4().hex[:8]}@example.com'}, format='json')
    assert saved.status_code == 200, saved.content
    return Contact.objects.get(pk=rid)


def _run(who, contact, command='invite'):
    return _as(who).post(f'/wcapi/contact/{contact.pk}/{command}/', {}, format='json')


def _parts(link):
    found = re.search(r'/accept\?c=(\d+)&t=(\S+)', link)
    return int(found.group(1)), found.group(2)


def _accept(link, chosen=''):
    contact_id, token = _parts(link)
    body = {'c': contact_id, 't': token}
    body['password'] = chosen or secrets.token_urlsafe(16)
    return APIClient().post('/wcapi/accept/', body, format='json')


def _login(contact, password):
    return APIClient().post('/wcapi/login/', {'email': contact.email, 'password': password}, format='json')


# ── the whole path ────────────────────────────────────────────────────

def test_an_admin_makes_a_person_invites_them_and_they_sign_in_with_the_role(mail_set_up):
    admin = _person('admin')
    pat = _make(admin, 'sales')
    assert pat.role == 'sales' and not invitation.has_login(pat) and not pat.is_superuser and not pat.is_staff
    assert _login(pat, secrets.token_urlsafe(8)).status_code == 401     # no way in before the link

    sent = _run(admin, pat)
    assert sent.status_code == 200, sent.content
    result = sent.json()['data']['result']
    assert result['sent'] is True and 'link' not in result              # emailed, not shown
    assert mail.outbox[-1].to == [pat.email]
    pat.refresh_from_db()
    assert not invitation.has_login(pat)                                # still no way in
    note = pat.comments['process'][-1]
    assert 'link emailed' in note['mgs'] and note['user_id'] == admin.pk    # who and when, on the record

    chosen = secrets.token_urlsafe(16)
    link = mail.outbox[-1].body
    assert _accept(link, chosen).status_code == 200
    signed_in = _login(pat, chosen)
    assert signed_in.status_code == 200, signed_in.content
    assert signed_in.json()['data']['user']['role'] == 'sales'
    assert _accept(link).status_code == 400                             # the link works once


@pytest.mark.parametrize('role', ['sales', 'accounting', 'support', 'agent', 'rep', 'customer'])
def test_only_an_admin_invites_one_of_our_own_people(mail_set_up, role):
    pat = _person('warehouse')
    refused = _run(_person(role), pat)
    assert refused.status_code in (403, 404), refused.content
    assert not mail.outbox and 'link' not in str(refused.content)


def _ctx(who, contact, acting_as=None):
    """The command's own gate, past the door's: in this data no other role reaches a stranger's
    contact at all (404), so the base is asked directly, as run_command would ask it."""
    from types import SimpleNamespace
    from apps.core.services.door import Actor
    return SimpleNamespace(obj=contact, actor=Actor(user=who, acting_as=acting_as), data={})


@pytest.mark.parametrize('command', [invitation.invite_command, invitation.uninvite_command])
def test_the_command_itself_refuses_everyone_but_an_admin_for_our_own_people(mail_set_up, command):
    from apps.core.services.door import Refused
    for role in ('accounting', 'sales', 'support', 'agent', 'rep'):
        for theirs in ('warehouse', 'admin', 'rep'):
            with pytest.raises(Refused) as refused:
                command(_ctx(_person(role), _person(theirs)))
            assert refused.value.status == 403 and refused.value.code == 'admin_only'
    with pytest.raises(Refused) as refused:                 # an agent acting as admin is still an agent
        command(_ctx(_person('agent'), _person('warehouse'), acting_as='admin'))
    assert refused.value.code == 'admin_only'
    assert not mail.outbox


def test_an_agent_acting_as_admin_invites_no_one(mail_set_up):
    pat, agent = _person('warehouse'), _person('agent')
    client = _as(agent)
    refused = client.post(f'/wcapi/contact/{pat.pk}/invite/', {}, format='json', HTTP_X_WC_ACT_AS='admin')
    assert refused.status_code in (401, 403), refused.content
    assert not mail.outbox


def test_a_superuser_invites_a_superuser_and_an_admin_does_not(mail_set_up):
    """Bill, 2026-12-25, Q654. The superuser makes the contact, ticks is_superuser, and invites."""
    boss, admin = _person('admin', is_superuser=True, is_staff=True), _person('admin')
    pat = _make(boss, 'admin')
    assert _as(boss).put(f'/wcapi/contact/{pat.pk}/', {'is_superuser': True}, format='json').status_code == 200
    refused = _run(admin, pat)
    assert refused.status_code == 403 and 'superuser_only' in str(refused.content) and not mail.outbox
    assert _run(boss, pat).status_code == 200
    chosen = secrets.token_urlsafe(16)
    assert _accept(mail.outbox[-1].body, chosen).status_code == 200
    assert _login(pat, chosen).status_code == 200
    pat.refresh_from_db()
    assert pat.is_superuser


def test_an_agent_login_and_a_contact_with_no_role_are_not_invited(mail_set_up):
    admin = _person('admin')
    assert 'no_login_role' in str(_run(admin, _person('agent')).content)
    assert 'no_login_role' in str(_run(admin, _person('user')).content)
    assert not mail.outbox


# ── no mail Connection ────────────────────────────────────────────────

def test_with_no_mail_connection_an_admin_is_handed_the_link_and_nothing_is_emailed():
    admin = _person('admin')
    pat = _make(admin, 'warehouse')
    answer = _run(admin, pat)
    assert answer.status_code == 200, answer.content
    result = answer.json()['data']['result']
    assert result['sent'] is False and result['why'] == 'no_mail_connection'
    assert not mail.outbox
    assert 'NOT EMAILED' in result['link_note'] and 'warehouse' in result['link_note']
    pat.refresh_from_db()
    note = pat.comments['process'][-1]
    assert 'not emailed' in note['mgs'] and note['user_id'] == admin.pk and note['time']
    assert result['link'] not in str(pat.comments)                      # the link is not kept on the record

    chosen = secrets.token_urlsafe(16)
    assert _accept(result['link'], chosen).status_code == 200
    assert _login(pat, chosen).json()['data']['user']['role'] == 'warehouse'


def test_with_no_mail_connection_anyone_else_is_refused_and_shown_no_link():
    from apps.core.services.door import Refused
    buyer = _person('customer')
    with pytest.raises(Refused) as refused:
        invitation.invite_command(_ctx(_person('sales'), buyer))
    assert refused.value.status == 503 and refused.value.code == 'no_mail_connection'
    assert 'accept?' not in str(refused.value.message) and 'Ask an admin' in refused.value.message
    assert not mail.outbox
    buyer.refresh_from_db()
    assert buyer.password == ''                                         # nothing was made or changed


# ── a link dies: expired, replaced, withdrawn ─────────────────────────

def test_an_expired_link_is_refused_and_inviting_again_gives_one_that_works(mail_set_up, monkeypatch, settings):
    from django.contrib.auth.tokens import default_token_generator
    admin = _person('admin')
    pat = _make(admin)
    assert _run(admin, pat).status_code == 200
    old = mail.outbox[-1].body
    later = datetime.datetime.now() + datetime.timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT + 60)
    monkeypatch.setattr(default_token_generator, '_now', lambda: later)
    assert _accept(old).status_code == 400
    assert _run(admin, pat).status_code == 200                          # re-invite
    assert len(mail.outbox) == 2
    assert _accept(mail.outbox[-1].body).status_code == 200


def test_inviting_again_kills_the_earlier_link(mail_set_up):
    admin = _person('admin')
    pat = _make(admin)
    _run(admin, pat)
    _run(admin, pat)
    first, second = mail.outbox[0].body, mail.outbox[1].body
    assert _accept(first).status_code == 400
    assert _accept(second).status_code == 200


def test_a_withdrawn_invitation_stops_working(mail_set_up):
    admin = _person('admin')
    pat = _make(admin)
    _run(admin, pat)
    assert _run(_person('sales'), pat, 'uninvite').status_code in (403, 404)
    gone = _run(admin, pat, 'uninvite')
    assert gone.status_code == 200 and gone.json()['data']['result']['withdrawn'] is True
    assert _accept(mail.outbox[-1].body).status_code == 400
    pat.refresh_from_db()
    assert not invitation.has_login(pat)
    assert 'contact~uninvite' in pat.comments['process'][-1]['mgs'] and pat.comments['process'][-1]['user_id'] == admin.pk


def test_nothing_is_withdrawn_once_the_password_is_chosen(mail_set_up):
    admin = _person('admin')
    pat = _make(admin)
    _run(admin, pat)
    chosen = secrets.token_urlsafe(16)
    assert _accept(mail.outbox[-1].body, chosen).status_code == 200
    assert _run(admin, pat, 'uninvite').status_code == 409
    assert _run(admin, pat).status_code == 409                          # has a password: forgot password is theirs
    assert _login(pat, chosen).status_code == 200


def test_the_days_limits_hold_for_our_own_people(mail_set_up):
    admin = _person('admin')
    pat = _make(admin)
    for _ in range(invitation.PER_CONTACT_PER_DAY):
        assert _run(admin, pat).status_code == 200
    assert _run(admin, pat).status_code == 429
    assert len(mail.outbox) == invitation.PER_CONTACT_PER_DAY


def test_a_mail_server_that_refuses_is_said(mail_set_up, monkeypatch):
    from common import outbound_mail
    def boom(**_):
        raise OSError('refused')
    monkeypatch.setattr(outbound_mail, 'send', boom)
    admin = _person('admin')
    refused = _run(admin, _make(admin))
    assert refused.status_code == 502 and 'send_failed' in str(refused.content)


def test_a_link_handed_out_before_a_promotion_does_not_open_the_login_after_it():
    """Review of fix/w9, item 6: with no mail an admin is handed the link; if the contact was then
    made a superuser (or given another role) before the link was used, the old link still opened
    the login, now a superuser's."""
    admin, boss = _person('admin'), _person('admin', is_superuser=True, is_staff=True)
    for who, change in ((boss, {'is_superuser': True}), (admin, {'role': 'admin'})):
        pat = _make(admin, 'sales')
        held = _run(admin, pat).json()['data']['result']['link']
        saved = _as(who).put(f'/wcapi/contact/{pat.pk}/', change, format='json')
        assert saved.status_code == 200, saved.content
        assert 'no longer works' in str(saved.content)
        assert _accept(held).status_code != 200, change
        pat.refresh_from_db()
        assert not invitation.has_login(pat)
        # inviting again gives one that works; a change that raises nothing leaves it alone
        fresh = _run(who, pat).json()['data']['result']['link']
        assert _as(admin).put(f'/wcapi/contact/{pat.pk}/', {'title': 'Buyer'}, format='json').status_code == 200
        assert _accept(fresh).status_code == 200


def test_a_person_who_has_a_password_keeps_it_when_their_role_changes():
    admin = _person('admin')
    pat = _make(admin, 'sales')
    chosen = secrets.token_urlsafe(16)
    assert _accept(_run(admin, pat).json()['data']['result']['link'], chosen).status_code == 200
    assert _as(admin).put(f'/wcapi/contact/{pat.pk}/', {'role': 'warehouse'}, format='json').status_code == 200
    assert _login(pat, chosen).status_code == 200


# ── after the link is used ────────────────────────────────────────────

def _with_a_password(admin):
    pat = _make(admin)
    chosen = secrets.token_urlsafe(16)
    _accept(invitation.link_for(pat), chosen)
    pat.refresh_from_db()
    return pat, chosen


def test_inviting_a_person_who_has_a_password_says_what_can_be_sent_instead(mail_set_up):
    admin = _person('admin')
    pat, _chosen = _with_a_password(admin)
    refused = _run(admin, pat)
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'has_login'
    assert refused.json()['error']['details'] == {'command': 'reset'}
    assert 'no invitation to send again' in refused.json()['message'] and 'new password' in refused.json()['message']


def test_with_no_mail_connection_that_answer_says_what_to_set_up_first():
    admin = _person('admin')
    pat, _chosen = _with_a_password(admin)
    refused = _run(admin, pat)
    assert refused.status_code == 409 and not (refused.json()['error'].get('details') or {}).get('command')
    assert 'set up the outbound mail Connection' in refused.json()['message']


# ── one rule for what a password may be ───────────────────────────────

def test_a_long_password_is_taken_and_signs_in(mail_set_up):
    pat = _make(_person('admin'))
    long_one = secrets.token_urlsafe(48)                                 # 64 characters
    assert _accept(invitation.link_for(pat), long_one).status_code == 200
    assert _login(pat, long_one).status_code == 200


def test_a_password_the_rule_refuses_is_refused_by_the_link_and_by_a_save_alike():
    admin = _person('admin')
    pat, chosen = _with_a_password(admin)
    for poor in ('abc123', '12345678901'):
        by_link = _accept(invitation.link_for(pat), poor)
        assert by_link.status_code == 400
        by_save = _as(admin).put(f'/wcapi/contact/{pat.pk}/', {'password': poor}, format='json')
        assert by_save.status_code == 400 and by_save.json()['error']['code'] == 'weak_password'
        assert by_link.json()['message'] in by_save.json()['message']    # each names the rule, in the same words
    assert _login(pat, chosen).status_code == 200


def test_an_admin_sets_a_password_by_a_save_and_it_signs_in():
    admin = _person('admin')
    pat, _chosen = _with_a_password(admin)
    new = secrets.token_urlsafe(40)
    assert _as(admin).put(f'/wcapi/contact/{pat.pk}/', {'password': new}, format='json').status_code == 200
    assert _login(pat, new).status_code == 200
