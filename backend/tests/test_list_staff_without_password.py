"""Deploy gate A (review of fix/w8): before the Cloudflare sign-in goes, list the staff who came in
only through it, so each is given a way in. The command reads only and prints no secret."""
import secrets

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


def _contact(email, role, password=None, **more):
    c = Contact.objects.create(email=email, role=role, **more)
    if password:
        c.set_password(password)
        c.save()
    return c


def test_it_lists_staff_with_no_password_and_nobody_else(capsys):
    word = secrets.token_urlsafe(16)
    admin = _contact('boss@example.com', 'admin', word)
    locked = _contact('warehouse@example.com', 'warehouse')
    unusable = _contact('sales@example.com', 'sales')
    unusable.set_unusable_password()
    unusable.save()
    flagged = _contact('flag@example.com', 'user', is_staff=True)
    _contact('gone@example.com', 'sales', is_active=False)            # inactive: cannot sign in anyway
    _contact('buyer@example.com', 'customer')                         # a customer's person: invited, not staff
    _contact('lead@example.com', 'user')                              # a contact with no login access
    _contact('works@example.com', 'accounting', secrets.token_urlsafe(16))
    before = list(Contact.objects.order_by('pk').values_list('pk', 'password', 'version', 'dt_modified'))

    call_command('list_staff_without_password')
    out = capsys.readouterr().out
    listed = [line for line in out.splitlines() if line.startswith('  no password:')]
    assert len(listed) == 3
    for person in (locked, unusable, flagged):
        assert any(f'contact {person.pk} ' in line and person.email in line for line in listed)
    assert 'role=warehouse' in out and 'is_staff' in out
    assert '3 active staff contact(s) have no usable password.' in out and '1 admin(s) can sign in by password.' in out
    for other in ('boss@', 'gone@', 'buyer@', 'lead@', 'works@'):
        assert other not in out
    # no secret is printed, and nothing is changed
    assert word not in out and admin.password not in out and 'pbkdf2' not in out and '!' not in out
    assert list(Contact.objects.order_by('pk').values_list('pk', 'password', 'version', 'dt_modified')) == before


def test_it_stops_a_deploy_when_no_admin_can_sign_in(capsys):
    Contact.objects.filter(role='admin').update(is_active=False)
    Contact.objects.filter(is_superuser=True).update(is_active=False)
    _contact('only@example.com', 'admin')
    with pytest.raises(CommandError, match='No admin can sign in by password') as stopped:
        call_command('list_staff_without_password')
    assert 'only@example.com' in capsys.readouterr().out
    # it names a command that exists (it named one this release deleted)
    from django.core.management import get_commands
    assert 'manage.py add_owner' in str(stopped.value) and 'add_owner' in get_commands()
