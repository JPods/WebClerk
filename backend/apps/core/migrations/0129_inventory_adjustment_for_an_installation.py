"""An installation that is running gets what the inventory adjustment needs (Bill, Q847): its form on the workorder's
definition (layout.form.adjustment), restate on the list of a workorder line's types, the new leaves in the 'all' sets
that '@all' roles read and write by (a leaf added later is in no list until someone adds it), and the report that lists
items to adjust. What a company has under these names stays. Frozen: the values are literals here, as init-bundle.json ships them.
"""
import copy
import time

from django.db import migrations
from django.db.models import Q

FORM = {'model': 'workorder',
 'family': 'exec',
 'sections': [{'type': 'header',
               'layout': 'three-column',
               'columns': [{'title': 'adjustment',
                            'title_ida': True,
                            'fields': [{'type': 'readonly', 'field': 'status', 'label': 'status'},
                                       {'field': 'purpose', 'label': 'purpose'},
                                       {'type': 'readonly', 'field': 'dt_created', 'label': 'dt_created'}]},
                           {'title': 'every line',
                            'fields': [{'field': 'config.adjustment.reason', 'label': 'reason'},
                                       {'field': 'config.adjustment.account', 'label': 'account'}]}]},
              {'type': 'panel',
               'label': 'lines',
               'content': 'adjustment',
               'config': {'columns': [{'path': 'item.ida_item'},
                                      {'path': 'item.description'},
                                      {'path': 'adjustment.on_hand', 'type': 'number', 'group': 'quantity'},
                                      {'path': 'adjustment.new_quantity',
                                       'type': 'number',
                                       'group': 'quantity',
                                       'edit': True},
                                      {'path': 'adjustment.change',
                                       'type': 'number',
                                       'group': 'quantity',
                                       'edit': True},
                                      {'path': 'adjustment.cost', 'type': 'number', 'group': 'cost'},
                                      {'path': 'adjustment.new_cost',
                                       'type': 'number',
                                       'group': 'cost',
                                       'edit': True},
                                      {'path': 'adjustment.reason', 'type': 'text', 'edit': True},
                                      {'path': 'adjustment.account', 'type': 'account', 'edit': True}],
                          'preview': ['account', 'name', 'debit', 'credit']}},
              {'type': 'panel',
               'label': 'comments',
               'config': {'channels': [{'key': 'process', 'color': 'var(--db-accent-green)', 'label': 'process'}]},
               'content': 'comments'}],
 'edit_rules': {'status_field': 'status',
                'open_statuses': ['', 'planned', 'open', 'draft'],
                'pend_statuses': ['journalized', 'released', 'received'],
                'closed_statuses': ['complete', 'canceled', 'void']}}

REPORT = {'uuid': '652b0cdf-8b7b-5267-9bd8-8f1c43bc6997',
 'ida': 'RPT-ITEM-ADJUSTMENT-LIST',
 'name': 'Inventory Adjustment List',
 'description': 'Downloads the selected items, or the one that is open, as a spreadsheet file with blank columns for '
                "the new quantity, new cost, reason and account. You are asked whether to list each item's parts "
                '(BOM) beneath it.',
 'target_model': 'item',
 'record_id': '',
 'output_type': 'export',
 'category': 'export',
 'role_required': '',
 'sort_order': 40,
 'explanation': 'Fill in the blank columns and have the file made into a bundle: one workorder of kind count with a '
                'restate line for each row you filled. Once imported it waits, open, for a person to preview and '
                'complete.',
 'paths': {},
 'config': {'action': 'inventory_adjustment_list',
            'download': True,
            'download_ext': 'csv',
            'download_mime': 'text/csv',
            'download_field': 'content',
            'params_from_record': {'ids': 'id'}},
 'editor_type': 'plain',
 'content': ''}

_LINE = tuple(f'adjustment.{key}' for key in ('account', 'change', 'cost', 'new_cost', 'new_quantity', 'on_hand', 'reason'))
LEAVES = {'workorder_line': _LINE,
          'workorder': ('config.adjustment.account', 'config.adjustment.reason', *(f'lines.{leaf}' for leaf in _LINE))}


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def forward(apps, schema_editor):
    Setting, Report = apps.get_model('core', 'Setting'), apps.get_model('core', 'Report')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__in=('workorder', 'workorder_line')).order_by('pk'):
        config = setting.config if isinstance(setting.config, dict) else {}
        done = []
        if setting.parent_model == 'workorder':
            form = (config.get('layout') or {}).get('form')
            if isinstance(form, dict) and 'adjustment' not in form:
                form['adjustment'] = copy.deepcopy(FORM)
                done.append('form adjustment')
        else:
            behavior = (config.get('behaviors') or {}).get('line_type')
            for holder, key in ((config.get('selectlists'), 'line_type'), (behavior, 'options')):
                have = holder.get(key) if isinstance(holder, dict) else None
                # A list that has count is the list of a workorder line's types; one that never had it is not completed here.
                if isinstance(have, list) and 'count' in map(_value, have) and 'restate' not in map(_value, have):
                    have.append({'label': 'Restate', 'value': 'restate'} if isinstance(have[0], dict) else 'restate')
                    done.append(f'line type restate on {key}')
        sets = (config.get('access') or {}).get('sets') or {}
        if isinstance(sets.get('all'), list) and not set(LEAVES[setting.parent_model]) <= set(sets['all']):
            sets['all'] = sorted({*sets['all'], *LEAVES[setting.parent_model]})
            done.append("the adjustment's leaves in access set all")
        if done:
            Setting.objects.filter(pk=setting.pk).update(config=config)
            print(f"  core.0129 {setting.parent_model}: {', '.join(done)}")
    from apps.core.services.access import clear_cache
    clear_cache()
    # A new database has no reports yet: the package brings them, this one among them.
    if not Report.objects.exists():
        return
    if Report.objects.filter(Q(ida=REPORT['ida']) | Q(uuid=REPORT['uuid'])).exists():
        print(f"  core.0129 Report {REPORT['ida']}: the company has one, left as it is")
        return
    now = int(time.time() * 1000)                                  # UTC epoch ms
    Report.objects.create(**copy.deepcopy(REPORT), is_active=True, dt_created=now, dt_modified=now)
    print(f"  core.0129 Report {REPORT['ida']}: added")


class Migration(migrations.Migration):
    dependencies = [('core', '0128_email_reports_for_an_installation')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
