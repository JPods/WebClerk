"""An installation that already has its reports gets RPT-ITEM-RETURN-BOM (Return to Bill of Materials) and RPT-WORKORDER-REVERSE
(Reverse Workorder), which make negative workorders for a person to finish (Bill, Q843, Q846). A company that has a report with
one of these keys keeps its own. Frozen: the rows are literals here, as init-bundle.json ships them.
"""
import copy
import time

from django.db import migrations
from django.db.models import Q

#: What the two share.
SHARED = {'record_id': '',
 'output_type': 'json',
 'category': 'function',
 'role_required': '',
 'paths': {},
 'editor_type': 'plain',
 'content': ''}
#: What each has of its own.
REPORTS = [{'uuid': '585ee0f9-6d30-508d-9782-5519e0258605',
  'ida': 'RPT-ITEM-RETURN-BOM',
  'name': 'Return to Bill of Materials',
  'description': 'Makes an open negative workorder for each selected item: the units out of stock, the parts of its '
                 'bill of materials back.',
  'target_model': 'item',
  'sort_order': 40,
  'explanation': 'You say how many of each. The workorder names no original, so its part lines are only a start: '
                 'correct them to what really came back, then complete it. Nothing moves before that. More than is '
                 'on hand is not taken back. An item with no bill of materials, or none on hand, is not made, and '
                 'the answer says why.',
  'config': {'action': 'return_to_bom',
             'ask': {'quantity': 'Make an open negative workorder for this item, with the parts of its bill of '
                                 'materials. Nothing moves until you check and complete it. How many go back?'},
             'params_from_record': {'ids': 'id'}}},
 {'uuid': 'bcb56867-62aa-5fdc-b089-a33ad154b3a3',
  'ida': 'RPT-WORKORDER-REVERSE',
  'name': 'Reverse Workorder',
  'description': 'Makes an open negative workorder for each selected workorder that was completed, with the parts it '
                 'consumed.',
  'target_model': 'workorder',
  'sort_order': 40,
  'explanation': 'Takes back what the workorder made and is not yet reversed. The new workorder names it as its '
                 'parent, so its parts are what that one used, in proportion. Check it, then complete it: nothing '
                 'moves before that. More than is on hand is not taken back. A count, one never completed and one '
                 'already reversed are not made, and the answer says why.',
  'config': {'action': 'reverse_workorder',
             'confirm': 'Make an open negative workorder that reverses this one? Nothing moves until you check and '
                        'complete it.',
             'params_from_record': {'ids': 'id'}}}]


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    # A new database has no reports yet: the package brings them, these among them.
    if not Report.objects.exists():
        return
    now = int(time.time() * 1000)                                  # UTC epoch ms
    for own in REPORTS:
        if Report.objects.filter(Q(ida=own['ida']) | Q(uuid=own['uuid'])).exists():
            print(f"  core.0129 Report {own['ida']}: the company has one, left as it is")
            continue
        Report.objects.create(**copy.deepcopy({**SHARED, **own}), is_active=True, dt_created=now, dt_modified=now)
        print(f"  core.0129 Report {own['ida']}: added")


class Migration(migrations.Migration):
    dependencies = [('core', '0128_email_reports_for_an_installation')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
