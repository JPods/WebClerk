"""A request that carries a Connection's key goes to the address asked and no other: a redirect is
not followed, so the key is not handed to another host (bundle door review B12)."""
import ast
from pathlib import Path

import pytest

SENDERS = ('apps/sync/views/po_so_bundle.py', 'apps/sync/services/bundle_send.py',
           'apps/sync/services/po_status_poll.py', 'apps/sync/views/form_library.py')
BACKEND = Path(__file__).resolve().parents[1]


def _requests_made(path):
    tree = ast.parse((BACKEND / path).read_text())
    return [node for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ('get', 'post') and isinstance(node.func.value, ast.Name)
            and node.func.value.id in ('requests', 'http_requests')]


@pytest.mark.parametrize('path', SENDERS)
def test_every_keyed_request_refuses_redirects(path):
    calls = _requests_made(path)
    assert calls, f'{path} makes no request: take it off this list'
    for call in calls:
        kept = {k.arg: k.value for k in call.keywords}
        assert isinstance(kept.get('allow_redirects'), ast.Constant) and kept['allow_redirects'].value is False, \
            f'{path}:{call.lineno} would follow a redirect with the key in its headers'
