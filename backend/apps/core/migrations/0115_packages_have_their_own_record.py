"""An installation learns that a package is a record of its own (Bill, 2026-12-26).

- Its documents' definitions stop naming shipping.packages and shipping.package_count, in their access sets,
  their roles' own lists and their layouts: a definition that names a leaf that is gone does not save.
- Order, Invoice and Customer show a packages tab, before their documents. One that has it is left alone.
- The Package definition and its two reports, the packing slip and the tag, are made as init-bundle.json
  ships them, where the installation has definitions and reports and lacks these. A new installation has
  neither yet: its package brings them.

Safe to run again; one way.
"""
import copy
import json
import time
import uuid
from pathlib import Path

from django.db import migrations

SHIPPED = Path(__file__).resolve().parents[3] / 'init-bundle.json'
TABBED = ('order', 'invoice', 'customer')
REPORTS = ('RPT-PACKAGE-SLIP', 'RPT-PACKAGE-TAG')
SETTING_KEYS = ('name', 'ida', 'scope', 'purpose', 'parent_model', 'explanation', 'config')
REPORT_KEYS = ('ida', 'name', 'description', 'target_model', 'record_id', 'output_type', 'category', 'role_required',
               'sort_order', 'explanation', 'paths', 'config', 'editor_type', 'content')


def gone(path):
    return isinstance(path, str) and (path in ('shipping.packages', 'shipping.package_count')
                                      or path.startswith('shipping.packages.'))


def without(node):
    """This part of a definition with no mention of the leaves that are gone."""
    if isinstance(node, list):
        return [without(n) for n in node if not (gone(n) or (isinstance(n, dict) and gone(n.get('field'))))]
    return {k: without(v) for k, v in node.items() if not gone(k)} if isinstance(node, dict) else node


def before_documents(tabs, tab, name):
    at = [name(t) for t in tabs].index('documents') if 'documents' in [name(t) for t in tabs] else len(tabs)
    return [*tabs[:at], tab, *tabs[at:]]


def with_tab(config):
    layout = copy.deepcopy(config.get('layout'))
    if not isinstance(layout, dict):
        return config
    tabs = layout.get('tabs')
    if isinstance(tabs, list) and 'packages' not in tabs:
        layout['tabs'] = before_documents(tabs, 'packages', lambda t: t)
    forms = layout.get('form')
    for form in forms.values() if isinstance(forms, dict) else ():
        for section in (form.get('sections') or []) if isinstance(form, dict) else ():
            if isinstance(section, dict) and section.get('type') == 'tabs' and isinstance(section.get('tabs'), list):
                content = lambda t: t.get('content') if isinstance(t, dict) else t      # noqa: E731
                if 'packages' not in [content(t) for t in section['tabs']]:
                    section['tabs'] = before_documents(section['tabs'], {'label': 'packages', 'content': 'packages'}, content)
    return {**config, 'layout': layout}


def forward(apps, schema_editor):
    from apps.core.services.access import clear_cache
    Setting, Report = apps.get_model('core', 'Setting'), apps.get_model('core', 'Report')
    definitions = Setting.objects.filter(purpose='wc:model')
    for row in definitions.order_by('pk'):
        if not isinstance(row.config, dict):
            continue
        config = without(row.config)
        if str(row.parent_model).lower() in TABBED:
            config = with_tab(config)
        if config != row.config:
            Setting.objects.filter(pk=row.pk).update(config=config)
    shipped, now = json.loads(SHIPPED.read_text()), int(time.time() * 1000)         # UTC epoch ms
    if definitions.exists() and not definitions.filter(parent_model='package').exists():
        [row] = [s for s in shipped['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'package']
        Setting.objects.create(uuid=uuid.uuid4(), is_active=True, security_level=1, dt_created=now, dt_modified=now,
                               **{k: row[k] for k in SETTING_KEYS})
    if Report.objects.exists():
        for row in (r for r in shipped['reports'] if r['ida'] in REPORTS):
            if not Report.objects.filter(ida=row['ida']).exists():
                Report.objects.create(uuid=row['uuid'], is_active=True, dt_created=now, dt_modified=now,
                                      **{k: row[k] for k in REPORT_KEYS if k in row})
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0114_packing_documents_report'), ('transactions', '0079_packed_goods_are_packages')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
