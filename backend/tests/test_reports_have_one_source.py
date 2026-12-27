"""A new installation's Reports come from init-bundle.json and nowhere else (Bill, 2026-12-26). The seeds made
most of them a second time under other idas, so a menu offered Invoice three times."""
import re
from collections import Counter
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.core.services.row_refusals import refuse_undeclared
from tests.shipped_reports import BACKEND, shipped

#: A Report the code looks up by ida: Report...(ida='X'), and the print a teaching step opens.
ASKED = re.compile(r"""Report[.\w]*\([^)\n]*\bida=['"]([\w-]+)['"]|['"]print['"]: ['"]([A-Z][\w-]+)['"]""")


@pytest.mark.parametrize('bundle', ['init-bundle.json', 'demo-bundle.json'])
def test_a_file_holds_each_report_once(bundle):
    rows = shipped(bundle)
    for key in (lambda r: (r['target_model'], r['name']), lambda r: r['ida'], lambda r: r['uuid']):
        assert {k: n for k, n in Counter(map(key, rows)).items() if n > 1} == {}


def test_a_search_is_shipped_as_one():
    assert {r['ida'] for r in shipped() if r['output_type'] == 'search' and r.get('purpose') != 'search-stored'} == set()


def test_every_report_the_code_names_is_shipped():
    named = {}
    for path in (BACKEND / 'apps').rglob('*.py'):
        if '/tests/' not in str(path) and '/migrations/' not in str(path):
            for found in ASKED.finditer(path.read_text()):
                named[found[1] or found[2]] = path.name
    assert named.pop('dry-run', None)                       # built in memory to test a hook, never stored
    assert named.pop('RPT-SAVE-LOG', None)                  # the example seed_hook_points makes for a developer
    assert 'MVP-INVOICE' in named
    assert {ida: where for ida, where in named.items() if ida not in {r['ida'] for r in shipped()}} == {}


def test_tools_letters_and_templates_hold_only_what_is_declared():
    rows = [r for r in shipped() if r['ida'].startswith(('admin-tool-', 'RPT-CONTACT-', 'wchq-rpt-'))]
    assert len(rows) > 14
    refuse_undeclared({'core.Report': rows})


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_an_installation_and_its_demo_hold_each_report_once():
    from apps.core.models import Report
    before = set(Report.objects.values_list('pk', flat=True))
    call_command('seed_freshstart')
    assert set(Report.objects.values_list('pk', flat=True)) == before
    call_command('unpack_init_bundle')
    call_command('load_demo_data', input=str(BACKEND / 'demo-bundle.json'))
    held = Counter(Report.objects.values_list('target_model', 'name'))
    assert {k: n for k, n in held.items() if n > 1} == {}
    assert {r['ida'] for r in shipped()} <= set(Report.objects.values_list('ida', flat=True))
