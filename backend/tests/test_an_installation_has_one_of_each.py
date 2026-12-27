"""What a new installation is left with is one of each Setting, and it opens."""
import io
from collections import Counter
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection

from tests.test_login_address_guard import _as, _boss

DEMO = str(Path(__file__).resolve().parents[1] / 'demo-bundle.json')


def _twice():
    from apps.core.models import Setting
    named = Counter(Setting.objects.values_list('purpose', 'ida'))
    return {key: n for key, n in named.items() if n > 1}


def _setting(ida, purpose, **more):
    from apps.core.models import Setting
    return Setting.authorized_create(ida=ida, purpose=purpose, name=ida, scope='system', **more)


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_an_installation_has_one_of_each_setting_and_opens_with_its_company():
    from apps.core.models import Contact, Setting
    Setting.objects.filter(purpose='wc:company_profile').delete()      # conftest's own: no install has it
    call_command('seed_freshstart')
    call_command('unpack_init_bundle')
    assert _twice() == {}
    assert Setting.objects.filter(purpose='wc:company_profile').count() == 1
    with connection.cursor() as cursor:           # the demo brings contact 1: the admin is not it
        cursor.execute("SELECT setval(pg_get_serial_sequence(%s, 'id'), 900000)", [Contact._meta.db_table])
    admin = _as(_boss())
    opened = admin.get('/wcapi/_bootstrap/')
    assert opened.status_code == 200, opened.content
    call_command('mark_data_set', 'demo', '--apply')
    call_command('load_demo_data', input=DEMO)
    assert _twice() == {}
    assert admin.get('/wcapi/_bootstrap/').status_code == 200


@pytest.mark.django_db
def test_a_file_brings_no_second_setting_of_one_name():
    """The installation's values stand, what it lacks is added, and one switched off is not brought back."""
    from apps.core.models import Setting
    from apps.core.services.record_import import import_records
    ours = _setting('one', 'wc:zz_test', config={'kept': 1})
    off = _setting('off', 'wc:zz_test', is_active=False)
    rows = [{'uuid': f'00000000-0000-4000-8000-00000000000{n}', 'ida': ida, 'purpose': 'wc:zz_test', 'name': ida,
             'scope': 'system', 'is_active': True, 'security_level': 1, 'config': {'kept': 2, 'more': 3}} for n, ida in enumerate(('one', 'off', 'new'))]
    done = import_records('core.Setting', rows, match_on=('uuid',), authoritative=True)
    assert (done['created'], done['updated'], done['errors']) == (1, 2, [])
    ours.refresh_from_db(), off.refresh_from_db()
    assert (ours.config['kept'], ours.config['more'], off.is_active) == (1, 3, False)
    assert Setting.objects.filter(purpose='wc:zz_test').count() == 3


@pytest.mark.django_db
def test_two_company_profiles_are_named_and_listed():
    from apps.core.models import Setting
    first = Setting.objects.get(purpose='wc:company_profile')
    second = _setting('company-profile', 'wc:company_profile')
    answer = _as(_boss()).get('/wcapi/_bootstrap/')
    assert answer.status_code == 409 and f'Settings {first.pk}, {second.pk}' in str(answer.content), answer.content
    out = io.StringIO()
    call_command('raise_installed_levels', stdout=out)
    assert f'wc:company_profile company-profile: {first.pk}, {second.pk}' in out.getvalue()
    assert Setting.objects.filter(purpose='wc:company_profile').count() == 2
