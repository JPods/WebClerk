"""An installation that already has its reports gets the three Email reports: RPT-INVOICE-EMAIL, RPT-ORDER-EMAIL and
RPT-QUOTE-EMAIL (Bill, Q835). core 0126 turned its invoice email off, and these are how a person sends one. A company
that has a report with one of these keys keeps its own. Frozen: the rows are literals here, as init-bundle.json ships them.
"""
import copy
import time

from django.db import migrations
from django.db.models import Q

#: What the three share.
SHARED = {'record_id': '',
 'output_type': 'email',
 'category': 'letter',
 'role_required': '',
 'sort_order': 5,
 'explanation': 'Sends the same email the document would send by itself, whatever the company has chosen for '
                'automatic email. A document that is held, has no contact or has no address is not sent, and the '
                'answer says why. What was sent is noted on the document.',
 'paths': {},
 'editor_type': 'plain',
 'content': ''}
#: What each has of its own.
REPORTS = [{'uuid': '109b1780-f4d8-5c97-ba95-72192228935b',
  'ida': 'RPT-INVOICE-EMAIL',
  'name': 'Email Invoice to Customer',
  'description': 'Emails each selected invoice, or the one that is open, to its contact now. You are asked first.',
  'target_model': 'invoice',
  'config': {'action': 'email_documents',
             'confirm': 'Email this invoice to its contact now?',
             'params': {'model': 'invoice'},
             'params_from_record': {'ids': 'id'}}},
 {'uuid': '86b5dc98-e112-5f3e-9b33-7ab69c219b28',
  'ida': 'RPT-ORDER-EMAIL',
  'name': 'Email Order to Customer',
  'description': 'Emails each selected order, or the one that is open, to its contact now. You are asked first.',
  'target_model': 'order',
  'config': {'action': 'email_documents',
             'confirm': 'Email this order to its contact now?',
             'params': {'model': 'order'},
             'params_from_record': {'ids': 'id'}}},
 {'uuid': '313de1e3-3f34-5b9c-bbf9-3bb8c3ec6480',
  'ida': 'RPT-QUOTE-EMAIL',
  'name': 'Email Quote to Customer',
  'description': 'Emails each selected quote, or the one that is open, to its contact now. You are asked first.',
  'target_model': 'quote',
  'config': {'action': 'email_documents',
             'confirm': 'Email this quote to its contact now?',
             'params': {'model': 'quote'},
             'params_from_record': {'ids': 'id'}}}]


def forward(apps, schema_editor):
    Report = apps.get_model('core', 'Report')
    # A new database has no reports yet: the package brings them, these among them.
    if not Report.objects.exists():
        return
    now = int(time.time() * 1000)                                  # UTC epoch ms
    for own in REPORTS:
        if Report.objects.filter(Q(ida=own['ida']) | Q(uuid=own['uuid'])).exists():
            print(f"  core.0128 Report {own['ida']}: the company has one, left as it is")
            continue
        Report.objects.create(**copy.deepcopy({**SHARED, **own}), is_active=True, dt_created=now, dt_modified=now)
        print(f"  core.0128 Report {own['ida']}: added")


class Migration(migrations.Migration):
    dependencies = [('core', '0127_letter_reports_that_sent_nothing_go')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
