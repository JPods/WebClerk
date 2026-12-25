"""The demo bundle is public with the repository and loads into installs that send mail: every
address in it is invented, and it carries no way to sign in (int1 review 6).

It held a real person's address on a customer and an order, three agent mailboxes on that order's
contact link, and the company's own general address in the profile. A demo install that sent an
order confirmation would have written to a real person. Invented addresses end `.fake`, which no
mail server delivers to.
"""
import json
import re
from pathlib import Path

BUNDLE = Path(__file__).resolve().parents[1] / 'demo-bundle.json'
#: Anything shaped like a mailbox or a message id: local part, @, a dotted host.
ADDRESS = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
#: Keys whose value would be a way in.
SECRET_KEY = re.compile(r'passw|secret|api_?key|credential|private_key|(^|_)token$', re.IGNORECASE)


def _values(node, key='', path=''):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _values(v, k, f'{path}.{k}')
    elif isinstance(node, list):
        for v in node:
            yield from _values(v, key, path)
    else:
        yield key, path, node


def test_every_address_in_the_demo_bundle_ends_fake():
    text = BUNDLE.read_text()
    real = sorted({found.split('@', 1)[1].lower() for found in ADDRESS.findall(text)
                   if not found.lower().endswith('.fake')})
    assert not real, f'addresses at {len(real)} host(s) that are not .fake: {real[:10]}'
    assert len(ADDRESS.findall(text)) > 500                       # the pattern still finds the demo's addresses


def test_the_demo_bundle_holds_no_password_and_no_secret():
    bundle = json.loads(BUNDLE.read_text())
    found = [path for key, path, value in _values(bundle)
             if SECRET_KEY.search(key) and value not in (None, '', False) and not str(value).startswith('!')]
    assert not found, found[:10]
    passwords = [value for key, _path, value in _values(bundle) if key == 'password']
    assert passwords and all(str(value).startswith('!') for value in passwords)      # Django's unusable mark


def test_the_demo_bundle_makes_no_superuser_and_no_staff_login():
    bundle = json.loads(BUNDLE.read_text())
    raised = [path for key, path, value in _values(bundle)
              if (key in ('is_superuser', 'is_staff') and value not in (False, None, 0, ''))
              or (key == 'role' and str(value).strip().lower() == 'superuser')]
    assert not raised, raised[:10]
    contacts = bundle['data']['core.Contact']
    assert len(contacts) > 50 and all(c.get('is_superuser') is False for c in contacts)
