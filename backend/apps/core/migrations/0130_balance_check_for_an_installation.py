"""An installation that already has its reports gets the Balance Check report, RPT-BALANCE-CHECK (Bill, Q868): the
balance check a person runs from the GL Journal list's Reports (services/balance_report.py). A new database has no
reports yet and is given this one by its package. A company that has a report with this ida or this uuid keeps its
own, so running this twice adds one record. Frozen: the row is a literal here, as init-bundle.json ships it.

Going back does nothing: the record stays. It is the company's once it is there, and only they remove it.
"""
import copy
import time

from django.db import migrations
from django.db.models import Q

REPORT = {'uuid': 'e6b90a6a-4ca6-53c2-9e72-50a9a84bd1af',
 'ida': 'RPT-BALANCE-CHECK',
 'name': 'Balance Check',
 'description': 'Runs every check that the books balance and lists each difference with its figures, the records '
                'involved and what to do. It only reads.',
 'target_model': 'gl_journal',
 'record_id': '',
 'output_type': 'print',
 'category': 'report',
 'role_required': 'accounting',
 'sort_order': 3,
 'explanation': 'For accounting, an admin and a superuser. Compares stock with its recorded changes and cost layers, '
                'payments and documents with what is applied to them, each ledger with its documents, stored '
                'balances with their records, and the inventory accounts with the posted stock; then lists the void, '
                'canceled or deleted documents that still count. A clean run says so with the time it ran. It '
                'repairs nothing: each kind of difference carries one sentence on its usual cause and what a person '
                'does. What each check compares: backend/apps/core/readmes/balance_check.md.',
 'paths': {},
 'config': {'template': 'balance_check'},
 'editor_type': 'plain',
 'content': ''}


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    # A new database has no reports yet: the package brings them, this one among them.
    if not Report.objects.exists():
        return
    if Report.objects.filter(Q(ida=REPORT['ida']) | Q(uuid=REPORT['uuid'])).exists():
        print(f"  core.0130 Report {REPORT['ida']}: the company has one, left as it is")
        return
    now = int(time.time() * 1000)                                  # UTC epoch ms
    Report.objects.create(**copy.deepcopy(REPORT), is_active=True, dt_created=now, dt_modified=now)
    print(f"  core.0130 Report {REPORT['ida']}: added")


class Migration(migrations.Migration):
    dependencies = [('core', '0129_inventory_adjustment_for_an_installation'),
                    ('transactions', '0096_adjustment_is_a_workorder_line_behavior')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
