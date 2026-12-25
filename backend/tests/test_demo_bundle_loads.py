"""The shipped demo bundle's records load on this tree (w4 report, 2026-12-25).

The bundle was packed in September; since then Contact.dt_joined became a number (UTC epoch ms)
and several columns went (is_deleted everywhere, a document's `sell`, a report's scripts), so
`load_demo_data --data-only` stopped at the first contact and a demo install started empty.
The file is corrected to the schema, and held to it here: a column that changes type or leaves
fails this test until the bundle is packed again.
"""
import json
from pathlib import Path

import pytest
from django.apps import apps
from django.core.management import call_command

BUNDLE = Path(__file__).resolve().parents[1] / 'demo-bundle.json'
NUMBERS = {'BigIntegerField', 'IntegerField', 'PositiveIntegerField', 'SmallIntegerField', 'BigAutoField',
           'AutoField', 'BooleanField', 'FloatField'}


def test_every_value_in_the_bundle_fits_a_column_of_its_model():
    wrong = set()
    for label, rows in json.loads(BUNDLE.read_text())['data'].items():
        fields = {f.attname: f for f in apps.get_model(label)._meta.concrete_fields}
        for row in rows:
            for name, value in row.items():
                if name not in fields:
                    wrong.add(f'{label}.{name}: not a column')
                elif value is None:
                    if not fields[name].null and not fields[name].has_default():
                        wrong.add(f'{label}.{name}: null')
                elif fields[name].get_internal_type() in NUMBERS and isinstance(value, str):
                    wrong.add(f'{label}.{name}: text where a number is stored')
    assert not wrong, sorted(wrong)


@pytest.mark.django_db
def test_the_demo_records_load_into_an_installed_database():
    """As install.sh leaves a new database (migrated, definitions in), then the sample company."""
    bundle = json.loads(BUNDLE.read_text())
    call_command('load_demo_data', input=str(BUNDLE), data_only=True)
    for label, rows in bundle['data'].items():
        Model = apps.get_model(label)
        ids = [row['id'] for row in rows]
        assert Model.objects.filter(pk__in=ids).count() == len(ids), label
    Contact = apps.get_model('core.Contact')
    joined = set(Contact.objects.filter(pk__in=[r['id'] for r in bundle['data']['core.Contact']])
                 .values_list('dt_joined', flat=True))
    assert all(isinstance(v, int) and v > 1_600_000_000_000 for v in joined)      # UTC epoch ms
    assert not Contact.objects.filter(pk__in=[r['id'] for r in bundle['data']['core.Contact']],
                                      password__startswith='pbkdf2').exists()    # no usable login ships
    # A second load changes nothing: every row is already there by its uuid.
    before = {label: apps.get_model(label).objects.count() for label in bundle['data']}
    call_command('load_demo_data', input=str(BUNDLE), data_only=True)
    assert before == {label: apps.get_model(label).objects.count() for label in bundle['data']}
