"""An encrypted payload travels inside the request; an envelope never names a file (S1-013; bundle
door review B3). The receiving server opens no path a sender names, and tells a sender one fixed
sentence when a payload cannot be read."""
import pytest
from cryptography.fernet import Fernet
from rest_framework.test import APIClient

from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_crypto
from apps.sync.services.bundle_crypto import NotAnEnvelope, PayloadTooLarge, decrypt_payload, encrypt_payload
from apps.sync.views.bundle_sync import NOT_DECRYPTED

pytestmark = pytest.mark.django_db
KEY = 'k-' + 'w' * 30


@pytest.fixture
def conn():
    c = Connection.objects.create(name='Partner', type='api', status='active')
    c.set_sync_key(KEY)
    c.save()
    return c


def _send(envelope):
    r = APIClient().post('/wcapi/sync/receive/', {'encrypted_payload': envelope}, format='json', HTTP_X_SYNC_KEY=KEY)
    return r.status_code, r.json()


def _names_a_file(path):
    """An envelope of the old large-payload kind, naming a path in place of content."""
    f = Fernet(bundle_crypto._derive_fernet_key(KEY))
    return {'inline': False, 'file_path': str(path), 'file_key': f.encrypt(Fernet.generate_key()).decode()}


def test_an_envelope_that_names_a_file_is_answered_the_same_whether_or_not_the_file_is_there(conn, tmp_path):
    there = tmp_path / 'there.enc'
    there.write_bytes(b'not a payload')
    answers = [_send(_names_a_file(p)) for p in (there, tmp_path / 'not-there.enc', tmp_path)]
    assert answers[0] == answers[1] == answers[2], 'the answer does not say what is on this disk'
    status, body = answers[0]
    assert status == 400 and body['data'] == {'ack': False} and body['error']['code'] == NOT_DECRYPTED
    assert str(tmp_path) not in str(body)
    assert not Bundle.objects.exists()


def test_no_path_is_opened(conn, tmp_path, monkeypatch):
    from pathlib import Path
    opened = []
    monkeypatch.setattr(Path, 'read_bytes', lambda self: opened.append(self) or b'')
    monkeypatch.setattr(Path, 'exists', lambda self: opened.append(self) or False)
    with pytest.raises(NotAnEnvelope):
        decrypt_payload(_names_a_file(tmp_path / 'x.enc'), KEY)
    assert opened == []


def test_a_wrong_key_and_a_broken_token_get_the_same_sentence(conn):
    other = encrypt_payload({'a': 1}, 'another-key-' + 'z' * 20)
    wrong_key, broken = _send(other), _send({'encrypted': 'not a token'})
    assert wrong_key == broken and broken[0] == 400 and broken[1]['error']['code'] == NOT_DECRYPTED


def test_a_payload_of_any_size_that_fits_a_request_is_sent_whole(conn):
    payload = {'type': 'zz_test', 'text': 'x' * 200_000}             # was written to a file above 64 KB
    envelope = encrypt_payload(payload, KEY)
    assert set(envelope) == {'encrypted', 'inline'} and envelope['inline'] is True
    assert decrypt_payload(envelope, KEY) == payload
    status, body = _send(envelope)
    assert status == 200 and body['data']['ack'] is True, body
    assert Bundle.objects.get(pk=int(body['data']['bundle_id'])).get_payload() == payload


def test_what_an_encrypted_payload_decrypts_to_is_read_for_passwords(conn):
    from apps.core.utils.secret_guard import scan_obj
    looks_like_one = 'my password is ' + 'Zz9' + '-harmless-' + 'Qq7!x'
    if not scan_obj({'note': looks_like_one}):
        pytest.skip('the scanner does not take this harmless stand-in for a password')
    status, body = _send(encrypt_payload({'type': 'zz_test', 'note': looks_like_one}, KEY))
    assert status == 422 and body['error']['code'] == 'secret_detected'
    assert not Bundle.objects.exists()


def test_a_payload_too_large_for_one_request_is_refused_before_it_is_sent(settings):
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
    with pytest.raises(PayloadTooLarge, match='smaller parts'):
        encrypt_payload({'text': 'x' * 100_000}, KEY)


def test_the_send_handler_says_why_a_large_bundle_was_not_sent(conn, settings):
    from apps.core.models.pending import Pending
    from apps.sync.services.bundle_send import handle_bundle_out
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
    Connection.objects.filter(pk=conn.pk).update(config={'endpoint': 'https://partner.invalid/wcapi/sync/receive/'})
    pending = Pending.objects.create(purpose='sync-bundle-out',
                                     config={'connection_id': conn.pk, 'payload': {'text': 'x' * 100_000}})
    assert handle_bundle_out(pending) is False
    pending.refresh_from_db()
    assert 'smaller parts' in pending.changes[-1]['message']
    assert not Bundle.objects.exists()
