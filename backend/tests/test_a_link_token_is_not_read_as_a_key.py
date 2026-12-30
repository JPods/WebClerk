"""WebClerk's own one-time link token is never read as a pasted key (suite m27, S3).

The link an owner (add_owner --link), an invited person and a person resetting a password are sent carries Django's
token, "<seconds since 2001 in base 36>-<32 hex>". When that number ends in "sk" (one second in every 1296) the token
holds "sk-<32 hex>", which secret_guard read as an OpenAI key: POST /wcapi/accept/ answered 422 for the whole life of a
link made in that second. A key of that kind starts with its "sk-", so the guard no longer finds one in the middle of a
word; a key pasted anywhere a key is pasted is still refused.

One door takes this token in a body the guard reads: /wcapi/accept/ (every link invitation.link_for makes goes there).
"""
import json
from datetime import datetime, timedelta

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.http import HttpResponse
from django.test import RequestFactory
from django.utils.http import base36_to_int, int_to_base36
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.utils.secret_guard import scan
from common.middleware.secret_guard import SecretGuardMiddleware

HEX = '0123456789abcdef' * 2
#: What the person chooses at the door, as tests/test_the_last_way_in_is_kept.py has it: a test's own, nobody's.
chosen = '-'.join(('zz', 'Quite', 'long', '7731'))


def _asked(contact_id, token) -> dict:
    """What the accept page sends."""
    body = {'c': str(contact_id), 't': token}
    body['password'] = chosen
    return body


def _second_ending_in_sk() -> int:
    """The latest second, counted as the token counts, whose base-36 form ends in "sk"."""
    now = int((datetime.now() - datetime(2001, 1, 1)).total_seconds())
    return now - (now - base36_to_int('sk')) % (36 * 36)


def _token_made_then(contact) -> str:
    second = _second_ending_in_sk()
    token = default_token_generator._make_token_with_timestamp(contact, second, default_token_generator.secret)
    assert int_to_base36(second).endswith('sk') and f'sk-{token.split("-")[1]}' in token
    return token


@pytest.mark.parametrize('stamp', ['dkf3sk', 'zzzzsk', '1sk'])
def test_a_token_whose_number_ends_in_sk_is_not_a_finding(stamp):
    token = f'{stamp}-{HEX}'
    assert scan(token) == []
    assert scan(f'https://zz.example.com/accept?c=7&t={token}') == []        # nor in the link, as an email's text holds it


@pytest.mark.parametrize('text, kind', [
    ('sk-' + 'A1b2' * 12, 'openai_key'),
    ('my key is sk-proj-' + 'A1b2' * 12, 'openai_key'),
    ('OPENAI_API_KEY=sk-' + HEX, 'openai_key'),
    ('"sk-' + HEX + '"', 'openai_key'),
    ('(sk-' + HEX + ')', 'openai_key'),
    ('key_sk-' + HEX, 'openai_key'),
    ('use sk-ant-api03-' + 'A' * 40, 'anthropic_key'),
    ('sk_live_' + 'A1b2' * 6, 'stripe_key'),
])
def test_a_key_where_a_key_is_pasted_is_still_found(text, kind):
    assert kind in [f.kind for f in scan(text)]


def test_the_accept_door_is_not_closed_to_such_a_token_and_is_to_a_key():
    door = SecretGuardMiddleware(lambda r: HttpResponse('through'))
    post = lambda body: door(RequestFactory().post('/wcapi/accept/', data=json.dumps(body), content_type='application/json'))  # noqa: E731
    assert post(_asked(7, f'dkf3sk-{HEX}')).content == b'through'
    assert post(_asked(7, f'sk-{HEX}')).status_code == 422


@pytest.mark.django_db
def test_a_link_made_in_that_second_sets_the_password():
    contact = Contact.objects.create(email='zz-sk-second@example.com', name_first='Zz', name_last='Sk', role='admin')
    contact.set_unusable_password()
    contact.save()
    done = APIClient().post('/wcapi/accept/', _asked(contact.pk, _token_made_then(contact)), format='json')
    assert done.status_code == 200, done.content
    contact.refresh_from_db()
    assert contact.check_password(chosen)
