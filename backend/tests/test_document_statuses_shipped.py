"""Document statuses the code writes are on the shipped list (Bill, 2026-11-29; E).

Support Q&A writes draft (asked), published (answered) and needs-review (scored low); help and
training pages are published. The shipped bundles listed only active, inactive, archived and
delete, so on a new installation those records carried values the door's list check refuses and
the status select could not show.
"""
import json
from pathlib import Path

import pytest
from django.core.management import call_command

BACKEND = Path(__file__).resolve().parents[1]
WRITTEN = ('draft', 'published', 'needs-review')


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'])
def test_every_shipped_bundle_lists_the_document_statuses_the_code_writes(name):
    bundle = json.loads((BACKEND / name).read_text())
    [definition] = [s for s in bundle['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'document']
    listed = [o['value'] for o in definition['config']['selectlists']['status']]
    assert set(WRITTEN) <= set(listed), listed


@pytest.mark.django_db
def test_ask_answer_score_and_search_on_a_database_built_from_the_shipped_bundles():
    call_command('seed_freshstart', verbosity=0)
    call_command('unpack_init_bundle', verbosity=0)
    from apps.ai_assistant.services import support_qa
    from apps.core.models import Contact
    from apps.core.services import select_lists
    from apps.core.services.door import Actor
    staff = Actor(user=Contact.objects.create(email='pat@example.test', role='support', name_first='Pat'), kind='user')
    seen = []
    asked = support_qa.ask_qa(staff, {'question': 'How do I void an invoice after it is posted?'})
    seen.append(asked['status'])
    seen.append(support_qa.answer_qa(staff, {'document_id': asked['id'], 'answer': 'Post a credit memo against it.'})['status'])
    found = support_qa.search_qa({'query': 'void invoice'})
    assert [r['id'] for r in found['results']] == [asked['id']]
    for _ in range(3):
        last = support_qa.score_qa(staff, {'document_id': asked['id'], 'score': 1})
    seen.append(last['status'])
    assert seen == ['draft', 'published', 'needs-review']
    for status in seen:
        assert select_lists.unlisted('document', {'status': status}) == {}, status



def test_a_held_hook_review_is_needs_review_and_on_the_list():
    """One word for one state (the lead, 2026-11-29): no writer says 'in_review'."""
    bundle = json.loads((BACKEND / 'init-bundle.json').read_text())
    [definition] = [s for s in bundle['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'document']
    listed = {o['value'] for o in definition['config']['selectlists']['status']}
    for rel in ('apps/ai_assistant/services/hook_review_hq.py', 'apps/core/management/commands/conform_envelopes.py'):
        text = (BACKEND / rel).read_text()
        assert 'in_review' not in text and "'needs-review'" in text, rel
    assert {'needs-review', 'archived'} <= listed
