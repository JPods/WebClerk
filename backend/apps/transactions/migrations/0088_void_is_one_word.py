"""A document that is void is spelled void, as the shipped status lists spell it (L2a-002). One stored as
"voided", which only the code wrote, is changed; one already void had no completed date, because the code looked
for the other word: it takes its last change, as 0075 gave the rest. A renamed
record's version moves on, so a form opened before does not save the old word back. Safe to run again; prints what it
changed."""
from django.db import migrations
from django.db.models import F

DOCUMENTS = ('Quote', 'Order', 'Invoice', 'Purchase', 'Receipt', 'Requisition', 'WorkOrder', 'Cash')


def void_is_one_word(apps, schema_editor):
    renamed = dated = 0
    for name in DOCUMENTS:
        model = apps.get_model('transactions', name)
        renamed += model.objects.filter(status='voided').update(status='void', version=F('version') + 1)
        for row in model.objects.filter(status='void', dt_completed=0).only('id', 'dt_modified', 'dt_created'):
            dated += model.objects.filter(pk=row.pk).update(dt_completed=row.dt_modified or row.dt_created or 1)
    if renamed or dated:
        print(f"\n  void: {renamed} record(s) spelled voided renamed; {dated} given a completed date")


class Migration(migrations.Migration):
    dependencies = [('transactions', '0087_pending_lists_cash_change')]
    operations = [migrations.RunPython(void_is_one_word, migrations.RunPython.noop)]
