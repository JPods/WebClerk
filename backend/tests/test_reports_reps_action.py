"""Alice tells the admin once that reps are outside the report loop (Bill, 2026-11-29)."""
import secrets

import pytest

from apps.core.models import Action, Contact
from apps.core.services import reports_reps

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def admin():
    from apps.core.models import Setting
    Setting.objects.get_or_create(purpose='wc:company_profile', defaults={'name': 'Company', 'config': {}})
    return Contact.objects.create(email=f'adm-{secrets.token_hex(3)}@example.com', role='admin', name_first='Ada')


def _rep():
    rep = Contact.objects.create(email=f'rep-{secrets.token_hex(3)}@example.com', role='rep')
    rep.set_password('x-' + secrets.token_hex(8))
    rep.save()
    return rep


def _actions():
    return Action.objects.filter(purpose=reports_reps.PURPOSE)


def test_no_reps_no_action():
    assert reports_reps.tell_admin() is None and not _actions().exists()


def test_a_rep_contact_without_a_login_does_not_count():
    Contact.objects.create(email='nologin@example.com', role='rep')
    assert reports_reps.tell_admin() is None


def test_one_action_while_there_are_reps_updated_not_repeated():
    _rep()
    first = reports_reps.tell_admin()
    _rep()
    assert reports_reps.tell_admin() == first and _actions().count() == 1
    action = Action.objects.get(pk=first)
    assert 'rep_single_record' in action.description['en'] and '2 rep logins' in action.action['en']


def test_alice_closes_it_when_the_reps_are_gone_and_reopens_if_they_return():
    rep = _rep()
    first = reports_reps.tell_admin()
    rep.is_active = False
    rep.save()
    assert reports_reps.tell_admin() is None
    assert Action.objects.get(pk=first).status == 'complete'
    rep.is_active = True
    rep.save()
    again = reports_reps.tell_admin()
    assert again and again != first


def test_an_admin_who_closed_it_is_not_told_again():
    _rep()
    first = Action.objects.get(pk=reports_reps.tell_admin())
    first.status = 'complete'                 # the admin read it and closed it
    first.save()
    assert reports_reps.tell_admin() is None
    assert reports_reps.tell_admin() is None
    assert _actions().count() == 1


def test_it_is_scheduled_daily():
    from django.conf import settings
    assert settings.CELERY_BEAT_SCHEDULE['alice-reports-reps-daily']['task'] == 'apps.ai_assistant.tasks.reports_reps_task'
