"""The verb mapping is read from the door's registry, so it cannot drift from the code
(Bill, 2026-11-29: a name-and-address mapping, available to Alice for training)."""
import pytest
from django.core.management import call_command

from apps.core.management.commands import verb_map
from apps.core.services import verbs
from apps.docs.models import Document

pytestmark = pytest.mark.django_db


def test_every_registered_command_is_in_the_mapping_with_its_models():
    by_verb = {r['verb']: r for r in verb_map.rows()}
    for (model, verb) in verbs.COMMANDS:
        assert model in by_verb[verb]['models']
    assert by_verb['ship']['address'] == '/wcapi/order/<id>/ship/'
    assert by_verb['receive']['address'].startswith('/wcapi/cash/_receive/')


def test_every_command_says_what_it_does():
    silent = [r['verb'] for r in verb_map.rows() if not r['what']]
    assert not silent, f'Say what these do, in the code or in verb_map.WHAT: {silent}'


def test_the_mapping_writes_names_with_a_tilde_and_never_a_dot():
    text = verb_map.markdown()
    assert '`order~ship`' in text and '`<model>~save`' in text
    assert 'PUT or PATCH' in text and '| `<model>~new` | POST | `/wcapi/<model>/` |' in text


def test_the_training_document_is_made_once_and_kept_current():
    call_command('verb_map', '--write-document')
    call_command('verb_map', '--write-document')
    docs = Document.objects.filter(name=verb_map.DOCUMENT_NAME)
    assert docs.count() == 1
    doc = docs.get()
    assert doc.status == 'active' and doc.body == verb_map.markdown() and doc.mime_type == 'text/markdown'
