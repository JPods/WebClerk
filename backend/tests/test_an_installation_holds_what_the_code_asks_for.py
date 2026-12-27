"""Every definition running code asks for by name is there after a new installation, and after the demo (Q688).

What is asked for is read from the code itself: each quoted ``wc:`` purpose, each ``ida=`` or ``..._IDA``
constant, and each model of the registry. One that may be absent is in MAY_BE_ABSENT with what happens then.
A new name that no package ships and nobody explains here fails, by name."""
import re

import pytest
from django.apps import apps
from django.core.management import call_command

from apps.core.constants.model_registry import MODEL_REGISTRY
from apps.core.models import Setting
from tests.shipped_reports import BACKEND

PURPOSE = re.compile(r"""['"](wc:[a-z][a-z_:-]*)['"]""")
IDA = re.compile(r"""(?:\bida\s*=\s*|\b[A-Z_]*IDA[A-Z_]*\s*=\s*)['"]([\w-]+)['"]""")

MADE_WHEN_USED = 'made the first time it is used'
IN_THE_BROWSER = 'a browser event or storage key, not a Setting'
OLD_NAME = 'a name from before wc:model; only a label or a check for a database that still has one'
MAY_BE_ABSENT = {
    'wc:approval': 'no approval rules: a status moves without one',
    'wc:db_defaults': 'the primary organization, once a person sets one',
    'wc:dual_pricing': 'off until the company turns it on',
    'wc:enrichment_panels': OLD_NAME, 'wc:detail_layout': OLD_NAME, 'wc:field_access': OLD_NAME,
    'wc:list_column_config': OLD_NAME, 'wc:workbench_fields': OLD_NAME, 'wc:schema_map': OLD_NAME,
    'wc:keywords': OLD_NAME,
    'wc:hook_points': 'no hook is allowed until the installation names its points',
    'wc:model_related': 'the dialog shows no related screens',
    'wc:page_help': 'the help dialog shows the help of the field',
    'wc:qa_counters': MADE_WHEN_USED, 'wc:qa_questions': 'in the list of purposes only', 'wc:test_parade': MADE_WHEN_USED,
    'wc:spreedly': 'an example in a comment: the purpose of a Connection',
    'conn-alice-dedup': MADE_WHEN_USED, 'athena-manifest': 'made by athena_sign; the check is skipped without it',
    'wc:cols:': IN_THE_BROWSER, 'wc:flightsim:item_ida': IN_THE_BROWSER, 'wc:reload-behaviors': IN_THE_BROWSER,
    'dry-run': 'built in memory to test a hook', 'serial': 'in a comment',
    'test-parade-results': MADE_WHEN_USED, 'test-parade-feedback': MADE_WHEN_USED,
}


def _asked() -> dict:
    asked = {}
    for root, kinds in ((BACKEND / 'apps', ('*.py',)), (BACKEND / 'common', ('*.py',)),
                        (BACKEND.parent / 'frontend/src', ('*.ts', '*.tsx'))):
        for path in (p for kind in kinds for p in root.rglob(kind)):
            if re.search(r'/(migrations|commands|tests|__tests__)/|\.test\.', str(path)):
                continue
            for line in path.read_text().splitlines():
                if not line.lstrip().startswith(('#', '//', '*')):
                    for name in PURPOSE.findall(line) + (IDA.findall(line) if path.suffix == '.py' else []):
                        asked.setdefault(name, path.name)
    return asked


def _absent(asked) -> dict:
    held = set(Setting.objects.filter(is_active=True).values_list('purpose', flat=True))
    for label in ('core.Setting', 'core.Report', 'docs.Document', 'sync.Connection'):
        held |= set(apps.get_model(label).objects.values_list('ida', flat=True))
    return {name: where for name, where in asked.items() if name not in held and name not in MAY_BE_ABSENT}


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_a_new_installation_and_the_demo_hold_all_of_it():
    asked = _asked()
    assert {'wc:model', 'wc:company_profile', 'wchq-conn-upstream'} <= set(asked) and len(asked) > 25
    for label in ('core.Report', 'docs.Document', 'sync.Connection'):
        apps.get_model(label).objects.all().delete()
    # What conftest gives a test database and an install does not have; what migrate makes stays.
    Setting.objects.filter(purpose__in=('wc:model', 'wc:company_profile')).delete()
    call_command('seed_freshstart')
    call_command('unpack_init_bundle')
    defined = Setting.objects.filter(purpose='wc:model', is_active=True)
    assert _absent(asked) == {}
    assert {meta.key for meta in MODEL_REGISTRY.values()} - set(defined.values_list('parent_model', flat=True)) == set()
    call_command('mark_data_set', 'demo', '--apply')            # the profile it was on was replaced
    call_command('load_demo_data', input=str(BACKEND / 'demo-bundle.json'))
    assert _absent(asked) == {}


def test_nothing_is_excused_that_no_code_asks_for():
    assert {name for name in MAY_BE_ABSENT if name not in _asked()} == set()
