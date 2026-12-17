"""The Athena network (Bill approved, 2026-11-29): out, switched off by default, only {sha256,
rule, mime_type, day}; back, HQ's signed format-2 advisory of known-bad fingerprints."""
import hashlib
from unittest import mock

import pytest

from apps.core.models import Setting
from apps.docs.models import Document
from apps.docs.services import athena_network
from apps.core.services import security_advisory as sa

pytestmark = pytest.mark.django_db
BAD = b'%PDF-1.4 a file the network knows'


def _wchq(**sections):
    s = Setting.objects.filter(purpose='wc:wchq_connection').first() or Setting(purpose='wc:wchq_connection', name='WCHQ')
    s._setting_create_authorized = True
    config = dict(s.config or {})
    for k, v in sections.items():
        config[k] = {**(config.get(k) or {}), **v}
    s.config, s.is_active = config, True
    s.save()


@pytest.fixture
def hq(settings):
    settings.WCHQ_URL, settings.WCHQ_API_KEY = 'https://hq.example', 'athena-token'


def _signed_doc():
    return Document.objects.create(name='x.pdf', mime_type='application/pdf', security_level=1, checksum='ab' * 32,
                                   config={'quarantine': {'status': 'rejected', 'reason': 'r', 'uploaded_by': 7}})


def test_nothing_goes_to_hq_while_the_switch_is_off(hq):
    post = mock.Mock()
    _wchq(sharing={'share_attack_fingerprints': False})
    doc = _signed_doc()
    assert athena_network.report([{'rule': 'R2', 'documents': [doc.pk]}], post=post) == [] and not post.called


def test_switched_on_it_sends_only_the_fingerprint_rule_type_and_day_once(hq):
    post = mock.Mock(return_value=mock.Mock(status_code=200))
    _wchq(sharing={'share_attack_fingerprints': True})
    doc = _signed_doc()
    sent = athena_network.report([{'rule': 'R2', 'documents': [doc.pk]}], post=post)
    assert len(sent) == 1 and set(sent[0]) == {'sha256', 'rule', 'mime_type', 'day'}
    args, kwargs = post.call_args
    assert args[0] == 'https://hq.example' + athena_network.WCHQ_ATTACK_PATH
    assert kwargs['headers'] == {'Authorization': 'Athena athena-token'} and kwargs['json']['sha256'] == 'ab' * 32
    assert 'x.pdf' not in str(kwargs) and '7' not in str([v for k, v in kwargs['json'].items() if k != 'day'])   # the day itself may hold a 7
    assert athena_network.report([{'rule': 'R2', 'documents': [doc.pk]}], post=post) == []      # once


def test_the_seeded_switch_is_off():
    import json
    from pathlib import Path
    backend = Path(__file__).resolve().parents[1]
    for name in ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'):
        [s] = [s for s in json.loads((backend / name).read_text())['settings'] if s.get('purpose') == 'wc:wchq_connection']
        assert s['config']['sharing']['share_attack_fingerprints'] is False


def _envelope(advisory):
    private, public = sa.make_key()
    return sa.sign(advisory, private), public


def test_format_one_still_reads_and_format_two_carries_fingerprints():
    one, key1 = _envelope(sa.build('r1', ['l'], []))
    assert sa.verify(one, key1)['format'] == 1
    two, key2 = _envelope(sa.build('r2', ['l'], [], refused_sha256=[hashlib.sha256(BAD).hexdigest()]))
    assert sa.verify(two, key2)['refused_sha256'] == [hashlib.sha256(BAD).hexdigest()]
    broken, key3 = _envelope({**sa.build('r3', ['l'], []), 'format': 2})
    with pytest.raises(sa.BadAdvisory):
        sa.verify(broken, key3)


def test_known_bad_is_kept_only_when_the_owner_accepts_blocklist_updates(settings, tmp_path):
    settings.DATA_DIR = tmp_path
    advisory = sa.build('r2', ['l'], [], refused_sha256=[hashlib.sha256(BAD).hexdigest()])
    _wchq(security={'accept_blocklist_updates': False})
    assert athena_network.keep(advisory) == 0 and not athena_network.is_known_bad(hashlib.sha256(BAD).hexdigest())
    _wchq(security={'accept_blocklist_updates': True})
    assert athena_network.keep(advisory) == 1 and athena_network.is_known_bad(hashlib.sha256(BAD).hexdigest())


def test_a_known_bad_file_is_refused_at_upload_and_by_athena(settings, tmp_path):
    from apps.docs.services import athena_review
    from apps.docs.services.document_sanitizer import sanitize_document
    settings.DATA_DIR = tmp_path
    _wchq(security={'accept_blocklist_updates': True})
    athena_network.keep(sa.build('r2', ['l'], [], refused_sha256=[hashlib.sha256(BAD).hexdigest()]))
    path = tmp_path / 'quarantine' / 'bad.pdf'
    path.parent.mkdir(parents=True)
    path.write_bytes(BAD)
    doc = Document.objects.create(name='bad.pdf', mime_type='application/pdf', security_level=1,
                                  checksum=hashlib.sha256(BAD).hexdigest(),
                                  path={'storage': 'quarantine', 'key': 'quarantine/bad.pdf'},
                                  config={'quarantine': {'status': 'pending'}})
    q = sanitize_document(doc, str(path))
    assert q['status'] == 'failed' and q['reason'] == athena_network.KNOWN_BAD_REASON
    result = athena_review.review(doc, file_path=str(path))
    assert not result.ok and athena_network.KNOWN_BAD_REASON in result.reasons and 'athena_network' in result.checks
