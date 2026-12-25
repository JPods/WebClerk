"""Stored ledger rows take the security level of the party they are for (L2c-022).

The ledger writers set no level, so every row was stored at 0, which only an admin reads. The
writers now stamp the level of the customer or vendor (or the person paid); this gives the rows
already stored the same. A row at any other level was set by someone and is left alone.
"""
from django.db import migrations
from django.db.models import OuterRef, Subquery

#: access.NEW_RECORD_LEVEL when this was written; what a row that names no party is stored at.
NO_PARTY_LEVEL = 1


def forward(apps, schema_editor):
    Ledger = apps.get_model('accounts', 'Ledger')
    OrgBase = apps.get_model('orgs', 'OrgBase')
    Contact = apps.get_model('core', 'Contact')
    unset = Ledger.objects.filter(security_level=0)
    unset.filter(org_id__isnull=False).update(security_level=Subquery(
        OrgBase.objects.filter(pk=OuterRef('org_id')).values('security_level')[:1]))
    unset.filter(org_id__isnull=True, contact_id__isnull=False).update(security_level=Subquery(
        Contact.objects.filter(pk=OuterRef('contact_id')).values('security_level')[:1]))
    unset.filter(org_id__isnull=True, contact_id__isnull=True).update(security_level=NO_PARTY_LEVEL)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0026_dt_completed'),
        ('orgs', '0015_dt_completed'),
        ('core', '0102_dt_completed'),
    ]

    # Not undone: which rows were at 0 before is not kept.
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
