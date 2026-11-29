"""The standing security check: Athena's verdict, Alice's Action, WC_HQ's signed advisory
(Bill, 2026-11-29)."""
import json
import secrets
from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.core.models import Action, Contact
from apps.core.services import security_advisory as adv
from apps.core.services import security_check as chk

pytestmark = pytest.mark.django_db


def _fail():
    return {'checked_by': 'athena', 'dt': '2026-11-29T02:10:00Z', 'lock_sha256': 'x', 'digest': 'd1', 'verdict': 'fail',
            'findings': [chk.finding('lock_drift', 'high', '1 installed package(s) differ', 'Run pip install'),
                         chk.finding('python_scan_not_run', 'note', 'not scanned')]}


def _pass():
    return {'checked_by': 'athena', 'dt': '2026-11-30T02:10:00Z', 'lock_sha256': 'x', 'digest': 'd2', 'verdict': 'pass',
            'findings': [chk.finding('advisory_not_active', 'note', 'not switched on')]}


# ── packages ────────────────────────────────────────────────────────────

def test_the_lock_names_what_is_installed():
    assert chk.check_lock() == []                    # this tree: the environment is the lock


def test_a_package_off_the_lock_or_missing_is_a_high_finding():
    found = chk.check_lock(pins={'django': '5.2.19', 'pillow': '13.0.0'}, installed={'django': '5.2.8'})
    assert [f['code'] for f in found] == ['lock_drift'] and found[0]['severity'] == 'high'
    assert 'django 5.2.8 (lock 5.2.19)' in found[0]['message'] and 'pillow missing' in found[0]['message']
    assert '--require-hashes' in found[0]['fix']


def test_lock_pins_reads_names_however_they_are_spelled():
    assert chk.lock_pins('Django==5.2.19 \\\n    --hash=sha256:ab\ndjangorestframework_simplejwt==5.5.1\n# note\n') == {
        'django': '5.2.19', 'djangorestframework-simplejwt': '5.5.1'}


def test_a_scanner_that_is_not_here_is_not_a_pass(monkeypatch):
    monkeypatch.setattr(chk.shutil, 'which', lambda name: None)
    assert [f['code'] for f in chk.scan_python()] == ['python_scan_not_run']
    assert [f['code'] for f in chk.scan_javascript()] == ['javascript_scan_not_run']
    assert chk.scan_python()[0]['severity'] == 'note'


def test_scanner_answers_become_findings(monkeypatch):
    monkeypatch.setattr(chk.shutil, 'which', lambda name: f'/bin/{name}')
    monkeypatch.setattr(chk, '_run', lambda cmd, cwd=None: json.dumps(
        {'dependencies': [{'name': 'django', 'version': '5.2.8', 'vulns': [{'id': 'A'}, {'id': 'B'}]},
                          {'name': 'amqp', 'version': '5.3.1', 'vulns': []}],
         'metadata': {'vulnerabilities': {'high': 1, 'critical': 0, 'moderate': 2, 'low': 0}}}))
    py, js = chk.scan_python(), chk.scan_javascript()
    assert py[0]['code'] == 'python_advisories' and '2 known' in py[0]['message'] and 'django 5.2.8' in py[0]['message']
    assert 'do not upgrade single packages' in py[0]['fix']
    assert js[0]['severity'] == 'high'
    monkeypatch.setattr(chk, '_run', lambda cmd, cwd=None: None)          # no network
    assert chk.scan_python()[0]['code'] == 'python_scan_not_run'


# ── platform and doors ──────────────────────────────────────────────────

def test_an_agent_login_that_is_a_superuser_is_found():
    assert chk.check_agent_logins() == []
    Contact.objects.create(email=f'agent-{secrets.token_hex(3)}@example.com', role='agent', is_superuser=True)
    found = chk.check_agent_logins()
    assert found[0]['code'] == 'agent_superuser' and found[0]['severity'] == 'high'


def test_the_frame_header_going_missing_is_found():
    from django.conf import settings
    without = [m for m in settings.MIDDLEWARE if 'clickjacking' not in m]
    with override_settings(MIDDLEWARE=without):
        assert 'frame_header' in [f['code'] for f in chk.check_platform()]
    assert 'frame_header' not in [f['code'] for f in chk.check_platform()]


def test_every_route_that_answers_without_a_login_has_been_looked_at():
    """A new public route fails here until its view is looked at and named in KNOWN_PUBLIC."""
    assert chk.check_doors() == []



def test_a_new_public_route_fails_the_check():
    found = chk.check_doors(routes=['wcapi/login/', 'wcapi/_new_thing/'])
    assert found[0]['code'] == 'unlisted_public_route' and 'wcapi/_new_thing/' in found[0]['message']
    assert 'wcapi/login/' not in found[0]['message']


def test_the_result_carries_a_verdict_and_a_digest():
    result = chk.run(scan=False)
    assert result['checked_by'] == 'athena' and result['verdict'] == 'pass' and len(result['digest']) == 64
    assert result['lock_sha256'] == chk.lock_sha256()
    assert 'advisory_not_active' in [f['code'] for f in result['findings']]     # not checked is said, not hidden


# ── Alice's Action ──────────────────────────────────────────────────────

def test_a_failed_check_makes_one_action_updated_and_closed_when_it_passes():
    Contact.objects.create(email=f'adm-{secrets.token_hex(3)}@example.com', role='admin', name_first='Ada')
    first = chk.tell_admin(_fail())
    action = Action.objects.get(pk=first)
    assert action.purpose == chk.PURPOSE and action.priority == 1
    assert action.refs['alice']['codes'] == ['lock_drift'] and action.refs['alice']['digest'] == 'd1'
    assert 'What to do: Run pip install' in action.description['en']

    again = _fail(); again['digest'] = 'd3'
    assert chk.tell_admin(again) == first                                   # updated, not another
    assert Action.objects.filter(purpose=chk.PURPOSE).count() == 1
    assert Action.objects.get(pk=first).refs['alice']['digest'] == 'd3'

    assert chk.tell_admin(_pass()) is None
    assert Action.objects.get(pk=first).status == 'complete'


def test_a_passing_check_opens_nothing():
    Contact.objects.create(email=f'adm-{secrets.token_hex(3)}@example.com', role='admin', name_first='Ada')
    assert chk.tell_admin(_pass()) is None
    assert not Action.objects.filter(purpose=chk.PURPOSE).exists()


# ── WC_HQ's advisory ────────────────────────────────────────────────────

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=dt_timezone.utc)


def _advisory(locks, items=(), issued=NOW):
    return adv.build('2026-11-29', list(locks), list(items), now=issued)


def test_a_signed_advisory_verifies_and_a_changed_one_does_not():
    private, public = adv.make_key()
    envelope = adv.sign(_advisory(['abc']), private)
    assert adv.verify(envelope, public)['current_locks'] == ['abc']

    changed = dict(envelope, advisory=envelope['advisory'].replace('abc', 'evil'))
    with pytest.raises(adv.BadAdvisory, match='signature'):
        adv.verify(changed, public)
    other_private, _ = adv.make_key()
    with pytest.raises(adv.BadAdvisory, match='signature'):
        adv.verify(adv.sign(_advisory(['abc']), other_private), public)       # someone else's key
    with pytest.raises(adv.BadAdvisory):
        adv.verify({'advisory': '{}'}, public)                                # no signature at all


def test_an_instance_on_a_current_lock_passes_and_one_behind_is_told_what_to_do():
    assert adv.judge(_advisory(['mine', 'older']), 'mine', now=NOW) == []
    items = [{'id': 'WC-2026-01', 'severity': 'high', 'summary': 'Django advisories', 'fixed_in': '2026-11-29'}]
    found = adv.judge(_advisory(['newer'], items), 'mine', now=NOW)
    assert found[0]['code'] == 'release_behind' and found[0]['severity'] == 'high'
    assert 'WC-2026-01' in found[0]['message'] and 'Nothing installs itself' in found[0]['fix']


def test_an_old_advisory_is_not_trusted_to_be_the_latest():
    old = _advisory(['mine'], issued=NOW - timedelta(days=adv.STALE_DAYS + 1))
    assert adv.judge(old, 'mine', now=NOW)[0]['code'] == 'advisory_stale'


def test_nothing_is_asked_until_the_key_is_set(monkeypatch):
    called = []
    monkeypatch.setattr(adv, 'fetch', lambda: called.append(1))
    with override_settings(WCHQ_ADVISORY_PUBLIC_KEY=''):
        assert [f['code'] for f in adv.check()] == ['advisory_not_active']
    assert called == []


def test_the_request_to_hq_carries_nothing_about_the_instance(monkeypatch):
    import requests
    seen = {}

    class Answer:
        status_code = 200
        def json(self):
            return {'advisory': '{}', 'signature': ''}

    def get(url, **kwargs):
        seen.update(url=url, kwargs=kwargs)
        return Answer()
    monkeypatch.setattr(requests, 'get', get)
    with override_settings(WCHQ_URL='https://hq.example', WCHQ_API_KEY='shared-secret'):
        adv.fetch()
    assert seen['url'] == 'https://hq.example/wcapi/get/bundle_security_advisory.json'
    assert set(seen['kwargs']) == {'timeout', 'allow_redirects'} and seen['kwargs']['allow_redirects'] is False


def test_a_forged_advisory_is_refused_and_acts_on_nothing(monkeypatch):
    private, public = adv.make_key()
    forger, _ = adv.make_key()
    monkeypatch.setattr(adv, 'fetch', lambda: adv.sign(_advisory(['x']), forger))
    with override_settings(WCHQ_ADVISORY_PUBLIC_KEY=public):
        found = adv.check()
    assert [f['code'] for f in found] == ['advisory_refused'] and found[0]['severity'] == 'medium'


def test_hq_does_not_answer_is_not_a_pass(monkeypatch):
    _, public = adv.make_key()
    monkeypatch.setattr(adv, 'fetch', lambda: None)
    with override_settings(WCHQ_ADVISORY_PUBLIC_KEY=public):
        assert [f['code'] for f in adv.check()] == ['advisory_not_reached']


# ── WC_HQ serves and publishes ──────────────────────────────────────────

def test_an_instance_that_publishes_none_serves_no_advisory(client):
    with override_settings(WCHQ_ADVISORY_FILE=''):
        assert client.get('/wcapi/get/bundle_security_advisory.json').status_code == 404


def test_hq_publishes_serves_and_an_instance_reads_it(client, tmp_path, monkeypatch):
    private, public = adv.make_key()
    target = tmp_path / 'advisory.json'
    monkeypatch.setenv('WCHQ_ADVISORY_PRIVATE_KEY', private)
    with override_settings(WCHQ_ADVISORY_FILE=str(target), WCHQ_ADVISORY_PUBLIC_KEY=public):
        call_command('security_advisory', '--publish', '--release', '2026-11-29', '--no-scan',
                     '--fixed', 'WC-2026-01|high|Django advisories|2026-11-29')
        answer = client.get('/wcapi/get/bundle_security_advisory.json')
        assert answer.status_code == 200
        envelope = answer.json()['data']                                       # wcapi's wrapper
        advisory = adv.verify(envelope, public)
        assert advisory['current_locks'] == [chk.lock_sha256()] and advisory['advisories'][0]['id'] == 'WC-2026-01'
        monkeypatch.setattr(adv, 'fetch', lambda: envelope)
        assert adv.check() == []                                              # this tree is the current release


def test_hq_refuses_to_publish_a_tree_that_fails_its_own_check(tmp_path, monkeypatch):
    private, _ = adv.make_key()
    monkeypatch.setenv('WCHQ_ADVISORY_PRIVATE_KEY', private)
    monkeypatch.setattr(chk, 'check_lock', lambda: [chk.finding('lock_drift', 'high', 'off the lock', '')])
    with override_settings(WCHQ_ADVISORY_FILE=str(tmp_path / 'a.json')):
        with pytest.raises(CommandError, match='fails its own security check'):
            call_command('security_advisory', '--publish', '--release', 'r', '--no-scan')
    assert not (tmp_path / 'a.json').exists()


def test_publishing_needs_hqs_key(tmp_path, monkeypatch):
    monkeypatch.delenv('WCHQ_ADVISORY_PRIVATE_KEY', raising=False)
    with override_settings(WCHQ_ADVISORY_FILE=str(tmp_path / 'a.json')):
        with pytest.raises(CommandError, match='only WC_HQ'):
            call_command('security_advisory', '--publish', '--release', 'r', '--no-scan')
