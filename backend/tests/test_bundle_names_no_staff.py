"""A bundle names none of the people it was packed by (review of the packer, 5 and 6): not on an
action's roster, not as who made or changed it, not as who wrote a comment, and no address at the
company's own domains. And an operations dataset has its own tag, or removing one removes both."""
import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import Action, Contact
from apps.core.services.comment_stamp import append_comment
from apps.core.services.demo_bundle import scrub_emails


def _pack(tmp_path, *more):
    out = tmp_path / 'operations.json'
    call_command('pack_demo_bundle', '--all', '--models', 'operations', *more, '--output', str(out))
    return out.read_text()


@pytest.mark.django_db
def test_an_actions_people_are_only_those_in_the_bundle(tmp_path):
    boss = Contact.objects.create_superuser(email='qboss@example.com', password=None, name_first='Qboss',
                                            name_last='Zowner', username='')
    crew = Contact.objects.create(email='crew@example.com', name_first='Crew', name_last='Lead', role='employee')
    action = Action.objects.create(ida='act-1', assigned_to=[{'id': boss.pk}, {'id': crew.pk}])
    append_comment(action, 'process', 'checked the span', user=boss)
    append_comment(action, 'process', 'set the span', user=crew)
    Action.objects.filter(pk=action.pk).update(
        comments=action.comments, created_by={'id': boss.pk, 'name': 'Qboss Zowner'}, updated_by={'id': boss.pk},
        # a roster entry never resolved to a contact still names the person
        assigned_to=[*action.assigned_to, {'attention': 'Qboss Zowner'}, {'email': 'QBOSS@example.com'}])

    text = _pack(tmp_path, '--demo-source', 'operations-test')
    [row] = [r for r in json.loads(text)['data']['core.Action'] if r['id'] == action.pk]
    assert [p['id'] for p in row['assigned_to']] == [crew.pk]
    assert row['created_by'] is None and row['updated_by'] is None
    assert [(e['user'], e['user_id'], e['mgs']) for e in row['comments']['process']] == [
        ('system', None, 'checked the span'), ('Crew Lead', crew.pk, 'set the span')]
    assert 'qboss' not in json.dumps(json.loads(text)['data']).lower()


@pytest.mark.parametrize('domain', ['jpods.com', 'webclerk.com'])
def test_a_company_address_is_replaced_like_any_other(domain):
    shown = scrub_emails({'note': f'ask pat.doe@{domain} today'})['note']
    assert 'pat.doe' not in shown and shown.endswith('.fake today')
    assert scrub_emails('pat@example.fake') == 'pat@example.fake'


def test_an_operations_dataset_is_named_apart_from_the_sample_company(tmp_path):
    with pytest.raises(CommandError, match='name this dataset with --demo-source'):
        _pack(tmp_path)
    assert not list(tmp_path.iterdir())
