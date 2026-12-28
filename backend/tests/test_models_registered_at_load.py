"""Every model is registered when its app's models package loads, not when admin.py happens to.

Browser pass 2026-12-26, defect 2: accounts.TaxJurisdiction was imported by apps/accounts/admin.py
only, so until Django admin's autodiscover ran, OrgBase.tax_jurisdiction pointed at a name. Anything
that read the relation tree before then (an app's ready() on an empty database did) cached the name
as the field's related_model for the life of the process, and the first seed_freshstart after
migrate failed on the six party models.

Run in a process of its own: this one has every module loaded already.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent

PROBE = r'''
import importlib, json, pkgutil, sys
import pytest  # noqa: F401  (settings then takes this for a test run: its own work folder)
import django
from django.contrib.admin.apps import AdminConfig
AdminConfig.ready = lambda self: None      # no autodiscover: nothing imports an admin.py
django.setup()
from django.apps import apps

unresolved = sorted(
    f'{m._meta.label}.{f.name} -> {f.remote_field.model}'
    for m in apps.get_models() for f in m._meta.get_fields()
    if getattr(f, 'remote_field', None) is not None and isinstance(f.remote_field.model, str))

late = []
for config in apps.get_app_configs():
    if not config.name.startswith('apps.'):
        continue
    package = importlib.import_module(config.name + '.models')
    for info in pkgutil.iter_modules(getattr(package, '__path__', [])):
        before = set(apps.get_models())
        importlib.import_module(f'{package.__name__}.{info.name}')
        late += sorted(m._meta.label for m in set(apps.get_models()) - before)
print('RESULT ' + json.dumps({'unresolved': unresolved, 'late': late}))
'''


def _probe():
    env = dict(os.environ)
    env['DJANGO_SETTINGS_MODULE'] = 'webclerk3_api.settings'
    # What an installation's .env says and has no default.
    env.update(PORTAL_URL='https://name.example.test', TRUSTED_PROXY_HOPS='0')
    # No database is opened; the name is one that does not exist, so nothing could be read if it were.
    env['LOCAL_DATABASE_NAME'] = 'wc_no_such_database_models_probe'
    out = subprocess.run([sys.executable, '-c', PROBE], cwd=BACKEND, env=env,
                         capture_output=True, text=True, timeout=300)
    lines = [line for line in out.stdout.splitlines() if line.startswith('RESULT ')]
    assert lines, f'the probe did not finish:\n{out.stdout[-2000:]}\n{out.stderr[-4000:]}'
    return json.loads(lines[-1][len('RESULT '):])


def test_no_relation_waits_for_admin_and_no_model_is_registered_late():
    found = _probe()
    assert found['unresolved'] == [], (
        'These relations name a model that is not registered when the models are loaded: '
        f"{found['unresolved']}. Import the model in its app's models/__init__.py.")
    assert found['late'] == [], (
        f"These models are registered only when something imports their module: {found['late']}. "
        "Import each in its app's models/__init__.py.")
