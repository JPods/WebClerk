"""load_demo_data takes a file, so the file is a door: only the models a bundle is packed from, only
their columns, and no way in (review of the packer, 4). A refusal writes nothing."""
import json
import uuid

import pytest
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import Contact
from apps.transactions.models import Project

pytestmark = pytest.mark.django_db


def _load(tmp_path, data, models=None, **more):
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps({'mode': 'preserve_ids', 'models': models or list(data), 'data': data, **more}))
    call_command('load_demo_data', input=str(path), data_only=not more.get('settings'))


def _project():
    return {'id': 990001, 'uuid': str(uuid.uuid4()), 'name': 'Good row'}


def _contact(**more):
    return {'id': 990002, 'uuid': str(uuid.uuid4()), 'email': 'pat@example.fake', 'password': '!', **more}


@pytest.mark.parametrize('data, models, says', [
    ({'sessions.Session': [{'session_key': 'x'}]}, None, 'sessions.Session: no bundle carries'),
    ({'core.Setting': [{'id': 990003}]}, None, 'core.Setting: no bundle carries'),
    ({'core.Contact': [_contact()]}, ['transactions.Project'], "core.Contact: in data but not in"),
    ({'core.Contact': [_contact(nickname='P')]}, None, 'core.Contact 990002: not a column: nickname'),
    ({'core.Contact': [_contact(is_superuser=True)]}, None, 'is_superuser is given on this installation'),
    ({'core.Contact': [_contact(is_staff=True)]}, None, 'is_staff is given on this installation'),
    ({'core.Contact': [_contact(password=make_password(uuid.uuid4().hex))]}, None, 'password is a secret'),
    ({'sync.Connection': [{'id': 990004, 'uuid': str(uuid.uuid4()), 'encryption': {'key': 'x'}}]}, None,
     'encryption is a secret'),
], ids=['session', 'setting', 'unlisted', 'column', 'superuser', 'staff', 'password', 'secret'])
def test_the_whole_load_is_refused_and_nothing_is_written(tmp_path, data, models, says):
    data = {'transactions.Project': [_project()], **data}
    with pytest.raises(CommandError) as refused:
        _load(tmp_path, data, models)
    assert says in str(refused.value) and str(refused.value).startswith('Nothing loaded.')
    assert not Project.objects.filter(pk=990001).exists() and not Contact.objects.filter(pk=990002).exists()


def test_a_plain_bundle_loads(tmp_path):
    _load(tmp_path, {'core.Contact': [_contact()], 'transactions.Project': [_project()]})
    assert Project.objects.filter(pk=990001).exists()
    assert not Contact.objects.get(pk=990002).has_usable_password()


@pytest.mark.parametrize('row, says', [({'is_superuser': True}, 'is_superuser is given on this installation'),
                                       ({'nickname': 'P'}, 'not a column: nickname')])
def test_the_by_uuid_route_is_held_to_the_same(tmp_path, row, says):
    """The file chooses its route, so the older one is no way round."""
    with pytest.raises(CommandError, match=says):
        _load(tmp_path, {'contact': [_contact(**row)]}, mode='by_uuid')
    assert not Contact.objects.filter(email='pat@example.fake').exists()


def test_a_refused_bundle_writes_no_setting_either(tmp_path):
    from apps.core.models import Setting
    setting = {'uuid': str(uuid.uuid4()), 'ida': 'refused-1', 'name': 'Refused', 'scope': 'system',
               'purpose': 'wc:refused', 'parent_model': '', 'config': {}}
    with pytest.raises(CommandError, match='no bundle carries'):
        _load(tmp_path, {'core.Setting': [{'id': 990003}]}, settings=[setting])
    assert not Setting.objects.filter(purpose='wc:refused').exists()


def test_what_the_packer_writes_by_tag_loads_again(tmp_path):
    person = Contact.objects.create(email='tagged@example.fake', role='customer')
    Contact.objects.filter(pk=person.pk).update(refs={**(person.refs or {}), 'source': 'demo-baseline'})
    out = tmp_path / 'by_tag.json'
    call_command('pack_demo_bundle', output=str(out))
    assert [row['email'] for row in json.loads(out.read_text())['data']['contact']] == ['tagged@example.fake']
    Contact.objects.filter(pk=person.pk).delete()
    call_command('load_demo_data', input=str(out), data_only=True)
    assert Contact.objects.filter(email='tagged@example.fake').exists()
