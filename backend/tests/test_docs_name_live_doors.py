"""Three in-repo files named doors that were removed (critic/fix-w1-diff.md, change 2). What a
readme or a command prints as an address must be an address that answers."""
from pathlib import Path

import pytest
from django.urls import Resolver404, resolve

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / 'frontend'

GONE = {
    'apps/products/readmes/serial_operations.md': ('/serials/receive/', '/serials/reference/', '/serials/search/',
                                                   '/serials/warranty/', '`/serials/{id}/issue/`', '`/serials/{id}/return/`'),
    'apps/products/readmes/pricing_operations.md': ('portal/js/views/customer/catalog.js',),
    'apps/core/management/commands/seed_contact_templates.py': ('/wcapi/template-fields/',),
}
LIVE = ('/wcapi/serial/1/issue/', '/wcapi/serial/1/return/', '/wcapi/products/items/1/serials/',
        '/wcapi/products/serials/1/history/', '/wcapi/products/serials/1/status/', '/wcapi/_report_fields/')


@pytest.mark.parametrize('path,words', GONE.items())
def test_a_removed_door_is_not_named(path, words):
    text = (BACKEND / path).read_text()
    assert not [w for w in words if w in text]


@pytest.mark.parametrize('address', LIVE)
def test_the_addresses_now_written_there_answer(address):
    try:
        resolve(address)
    except Resolver404:
        pytest.fail(f'{address} is written in a readme and is not a route')


def test_the_portal_catalog_page_named_in_the_pricing_readme_exists():
    assert 'frontend/src/pages/Portal/CustomerConsole.tsx' in (BACKEND / 'apps/products/readmes/pricing_operations.md').read_text()
    assert (FRONTEND / 'src/pages/Portal/CustomerConsole.tsx').is_file()
