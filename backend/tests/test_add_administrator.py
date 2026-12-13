"""A fresh install's first people (install rehearsal, 2026-12-12): add_administrator makes an
admin who is not a superuser and prints a link that sets their password once."""
import io
from urllib.parse import parse_qs, urlparse

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

pytestmark = pytest.mark.django_db


def _run(**kw):
    out = io.StringIO()
    call_command('add_administrator', email=kw.get('email', 'pat@example.fake'),
                 first=kw.get('first', 'Pat'), last=kw.get('last', 'Lee'), stdout=out)
    return out.getvalue()


def test_makes_an_admin_who_is_not_a_superuser(settings):
    from django.contrib.auth.tokens import default_token_generator
    from apps.core.models import Contact
    from apps.core.services import system_admin
    settings.PORTAL_URL = 'https://name.example.fake'
    out = _run()
    pat = Contact.objects.get(email='pat@example.fake')
    assert (pat.role, pat.is_active, pat.is_superuser, pat.is_staff) == ('admin', True, False, False)
    assert not pat.has_usable_password()
    link = [line for line in out.splitlines() if line.startswith('https://name.example.fake/accept?')][0]
    query = parse_qs(urlparse(link).query)
    assert query['c'] == [str(pat.pk)]
    assert default_token_generator.check_token(pat, query['t'][0])
    assert system_admin.admins().filter(pk=pat.pk).exists()


def test_run_again_gives_a_new_link_and_no_second_person(settings):
    from apps.core.models import Contact
    settings.PORTAL_URL = 'https://name.example.fake'
    _run()
    assert 'exists' in _run(email='PAT@example.fake')
    assert Contact.objects.filter(email__iexact='pat@example.fake').count() == 1


def test_a_person_with_a_password_is_left_alone(settings):
    from apps.core.models import Contact
    settings.PORTAL_URL = 'https://name.example.fake'
    _run()
    pat = Contact.objects.get(email='pat@example.fake')
    pat.set_password('a long enough secret 91'); pat.save()
    with pytest.raises(CommandError, match='already has a password'):
        _run()


def test_a_live_instance_refuses_a_localhost_link(settings):
    settings.DEBUG = False
    settings.PORTAL_URL = 'http://localhost:5173'
    with pytest.raises(CommandError, match='PORTAL_URL'):
        _run()
