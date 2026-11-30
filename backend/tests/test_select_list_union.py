"""A select list both seeds carry is a union on unpack (the lead, 2026-11-29)."""
import pytest
from django.core.management import call_command


def test_the_merge_unions_a_list_both_seeds_carry():
    from apps.core.services.record_import import deep_merge_baseline
    current = {'selectlists': {'purpose': [{'value': 'a', 'label': 'Mine'}, {'value': 'b', 'label': 'B'}]}, 'x': [1]}
    incoming = {'selectlists': {'purpose': [{'value': 'c', 'label': 'C'}, {'value': 'a', 'label': 'Theirs'}]}, 'x': [2]}
    merged = deep_merge_baseline(current, incoming)
    assert merged['selectlists']['purpose'] == [{'value': 'a', 'label': 'Mine'}, {'value': 'b', 'label': 'B'},
                                                {'value': 'c', 'label': 'C'}]
    assert merged['x'] == [1]                       # outside selectlists a list is still the owner's


@pytest.mark.django_db
def test_a_fresh_install_gets_the_bundles_document_purposes():
    call_command('seed_freshstart', verbosity=0)
    call_command('unpack_init_bundle', verbosity=0)
    from apps.core.services import select_lists
    purposes = select_lists.lists('document')['purpose']
    assert {'attachment', 'support_qa', 'alice-help'} <= set(purposes)
