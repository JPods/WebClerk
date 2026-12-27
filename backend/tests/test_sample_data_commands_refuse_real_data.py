"""A command that makes, rewrites or deletes sample records runs only on data declared demo, training or
dev (Q569). The commands themselves run here, from the shell's side and from Admin Tools."""
import pytest
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from apps.core.models import Action, Contact, Report, Setting
from apps.products.models import Item
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
COMMANDS = ('seed_demo', 'remove_demo_data', 'load_demo_data')


@pytest.fixture
def sample():
    """A row the removal would take, tagged as staff could tag it."""
    return Action.objects.create(ida='act-1', refs={'demo_source': 'demo-baseline'})


def _counts():
    return Item.objects.count(), Contact.objects.count(), Action.objects.count(), Setting.objects.count()


@pytest.mark.parametrize('command, options', [
    ('seed_demo', {}), ('seed_demo', {'force': True}), ('remove_demo_data', {}), ('remove_demo_data', {'source': 'x'}),
    ('load_demo_data', {}), ('load_demo_data', {'settings_only': True}), ('load_demo_data', {'data_only': True})])
@pytest.mark.parametrize('server', ['live', 'demo'])            # .env alone is not believed
def test_on_a_real_companys_data_it_refuses_and_changes_nothing(sample, settings, command, options, server):
    settings.DATA_SET_KIND = server
    before = _counts()
    with pytest.raises(CommandError, match="real company's data"):
        call_command(command, **options)
    assert _counts() == before and Action.objects.filter(pk=sample.pk).exists()


@pytest.mark.parametrize('command', COMMANDS)
def test_a_superuser_is_refused_in_admin_tools_too(sample, command):
    Report.objects.filter(config__command=command).delete()
    Report.objects.create(ida=f't-{command}', name=command, target_model='setting', category='utility',
                          role_required='superuser', config={'command': command})
    owner = Contact.objects.create(email='owner@example.com', role='admin', is_superuser=True)
    before = _counts()
    r = sign_in(APIClient(), owner).post('/wcapi/_manage/', {
        'action': 'run_admin_tool', 'params': {'command': command, 'args': []}}, format='json')
    assert r.status_code >= 400 and "real company's data" in r.content.decode(), r.content
    assert _counts() == before


def test_on_demo_data_the_removal_runs(sample, demo_data):
    call_command('remove_demo_data')
    assert not Action.objects.filter(pk=sample.pk).exists()
