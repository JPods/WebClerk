"""No bundle carries a password (D3-06, 2026-12-25). demo-bundle.json shipped two active portal
logins with real hashes, so whoever knew those passwords had a login wherever it was loaded."""
import json
import re
from pathlib import Path

import pytest
from django.contrib.auth.hashers import is_password_usable
from django.core.management import call_command

BACKEND = Path(__file__).resolve().parents[1]
BUNDLES = sorted({*BACKEND.glob('*bundle*.json'), *BACKEND.parent.glob('*bundle*.json'),
                  *BACKEND.glob('apps/*/fixtures/*.json')})
#: How Django writes a password hash: algorithm$...
HASH = re.compile(r'^(pbkdf2_\w+|argon2\w*|bcrypt\w*|scrypt|md5|sha1)\$')


def _strings(node, key=''):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, k)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v, key)
    elif isinstance(node, str):
        yield key, node


@pytest.mark.parametrize('path', BUNDLES, ids=lambda p: str(p.relative_to(BACKEND.parent)))
def test_a_shipped_bundle_holds_no_usable_password(path):
    found = [key for key, value in _strings(json.loads(path.read_text()))
             if HASH.match(value) or (key == 'password' and value and is_password_usable(value))]
    assert not found, f'{len(found)} usable password(s) in {path.name}'


@pytest.mark.django_db
@pytest.mark.parametrize('mode', [['--all'], []])
def test_packing_never_writes_one(tmp_path, django_user_model, mode):
    person = django_user_model.objects.create_user(email='pat@example.fake', password='x', username='', role='customer')
    person.refs = {**(person.refs or {}), 'roles': ['user_customer'], 'source': 'demo-baseline'}
    person.save()
    out = tmp_path / 'packed.json'
    call_command('pack_demo_bundle', *mode, '--output', str(out))
    data = json.loads(out.read_text())['data']
    [row] = [r for r in data.get('core.Contact') or data['contact'] if r['id'] == person.pk]
    assert not is_password_usable(row['password'])
