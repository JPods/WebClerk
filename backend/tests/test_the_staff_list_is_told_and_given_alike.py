"""The screens ask for the staff list (contact?is_staff=true) only where /wcapi/_permissions/ says the role views
contact.is_staff (frontend StaffBadgePrefsContext, D3). So the two answers must agree for every role: told yes and
refused is the 400 the portal pages logged on each load, told no and given is a badge that never shows. Asked as a
new installation is left, where no portal role views it."""
import pytest
from django.core.management import call_command

from apps.core.services import access
from tests.command_roles import login


@pytest.mark.django_db
def test_the_staff_list_is_given_where_the_role_is_told_it_views_is_staff():
    call_command('seed_freshstart', verbosity=0)
    call_command('unpack_init_bundle', verbosity=0)
    access.clear_cache()
    answers = {}
    for role in sorted({*access.PORTAL_ROLES, *access.STAFF_ROLES} - {'superuser'}):
        client = login(role)[1]
        told = client.get('/wcapi/_permissions/').json()['data']['models']['contact']
        given = client.get('/wcapi/contact/', {'is_staff': 'true', 'limit': 500})
        answers[role] = ('is_staff' in told['view_fields'], given.status_code)
    assert {r: a for r, a in answers.items() if a not in ((True, 200), (False, 400))} == {}
    assert {r for r, (told, _status) in answers.items() if not told} == set(access.PORTAL_ROLES)
