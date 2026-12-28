"""Alice names a system administrator and asks each human admin to confirm; no agent login is
asked (the lead, 2026-11-29: wc_demo asked Alice and Allie, who cannot confirm it)."""
import pytest

from apps.core.models import Action, Contact, Setting
from apps.core.services import system_admin

pytestmark = pytest.mark.django_db


def test_each_human_admin_is_asked_once_and_no_agent():
    profile = Setting.objects.filter(purpose='wc:company_profile').first() or Setting(purpose='wc:company_profile', name='Company')
    profile._setting_create_authorized = True
    profile.config, profile.is_active = {**(profile.config or {}), 'system_admin': None}, True
    profile.save()
    bill = Contact.objects.create(email='bill@example.com', role='admin', name_first='Bill')
    claude = Contact.objects.create(email='claude@example.com', role='admin', name_first='Claude')
    Contact.objects.create(email='alice@x.internal', role='agent', is_superuser=True, name_first='Alice')
    Contact.objects.create(email='allie@x.internal', role='agent', is_superuser=True, name_first='Allie')
    named = system_admin.current()
    asked = sorted(a.assigned_to[0]['id'] for a in Action.objects.filter(purpose=system_admin.ACTION_PURPOSE))
    assert named['id'] == bill.pk and asked == sorted([bill.pk, claude.pk])
    system_admin.current()                                         # read again: nobody asked again
    assert Action.objects.filter(purpose=system_admin.ACTION_PURPOSE).count() == 2


def test_confirmations_sent_to_agents_are_completed_report_first(capsys, backup_file):
    from django.core.management import call_command
    agent = Contact.objects.create(email='allie@x.internal', role='agent', is_superuser=True)
    human = Contact.objects.create(email='bill@example.com', role='admin')
    to_agent = Action.objects.create(purpose=system_admin.ACTION_PURPOSE, status='open', action={'en': 'Confirm'},
                                     description={'en': 'Confirm.'}, assigned_to=[{'id': agent.pk, 'email': agent.email}])
    to_human = Action.objects.create(purpose=system_admin.ACTION_PURPOSE, status='open', action={'en': 'Confirm'},
                                     assigned_to=[{'id': human.pk}])
    call_command('close_agent_confirmations')
    assert f'Action {to_agent.pk}' in capsys.readouterr().out
    to_agent.refresh_from_db()
    assert to_agent.status == 'open'
    call_command('close_agent_confirmations', '--apply', '--backup', backup_file)
    to_agent.refresh_from_db(); to_human.refresh_from_db()
    assert to_agent.status == 'complete' and 'agent login cannot confirm' in to_agent.description['en']
    assert to_human.status == 'open'
