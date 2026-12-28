"""The document purposes the upload screens and the code send are on the document's list.

An upload now goes through the save door, which refuses a purpose that is not on the list, and the shipped list
had photo and attachment of the eight the upload panel offers: a video, a spec, a drawing, a receipt, a qa file
and an "other" were each refused (review of fix/s2-doors, must-fix 2). Values are added at the end of an
installed list; none is changed or taken away. A definition with no purpose list takes any purpose, and is left
so. A second run adds nothing.
"""
from django.db import migrations

#: What FileUploadPanel offers, then what the code writes on a document.
SENT = {'photo': 'Photo', 'video': 'Video', 'attachment': 'Attachment', 'spec': 'Spec', 'drawing': 'Drawing',
        'receipt': 'Receipt', 'qa': 'QA', 'other': 'Other', 'demo-seed': 'Demo document', 'hook-review': 'Hook review',
        'serial-trends': 'Serial trends', 'support-qa': 'support-qa', 'session': 'session', 'help-alice': 'help-alice',
        'checklist': 'Checklist', 'standard-answers': 'Standard answers'}


def add(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    seen = added = 0
    for setting in Setting.objects.filter(purpose='wc:model', parent_model__iexact='document').order_by('pk'):
        lists = (setting.config or {}).get('selectlists') or {}
        have = lists.get('purpose')
        if not isinstance(have, list) or not have:
            continue
        seen += 1
        values = {o.get('value') if isinstance(o, dict) else o for o in have}
        new = [{'value': v, 'label': label} for v, label in SENT.items() if v not in values]
        if new:
            Setting.objects.filter(pk=setting.pk).update(
                config={**setting.config, 'selectlists': {**lists, 'purpose': have + new}})
            added += len(new)
    print(f'\n  document purposes: {seen} list(s) read, {added} value(s) added')


class Migration(migrations.Migration):

    dependencies = [('core', '0123_agent_logins_are_marked')]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
