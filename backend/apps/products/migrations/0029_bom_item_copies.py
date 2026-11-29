from django.db import migrations


# A bill of material line's parent_ida, parent_description, child_ida and child_description are
# copies of its items' (Bill, 2026-11-28). Nothing kept them: every parent_description was empty.
# Each line takes its items' ida and description (the name where there is no description).

def forward(apps, schema_editor):
    Line = apps.get_model('products', 'BillOfMaterial')
    Item = apps.get_model('products', 'Item')
    items = {pk: ((ida or '')[:120], (description or name or '')[:255])
             for pk, ida, description, name in Item.objects.values_list('pk', 'ida', 'description', 'name')}
    for line in Line.objects.all().only('pk', 'parent_item_id', 'child_item_id', 'parent_ida',
                                        'parent_description', 'child_ida', 'child_description'):
        wanted = {}
        for fk, ida_field, description_field in (('parent_item_id', 'parent_ida', 'parent_description'),
                                                 ('child_item_id', 'child_ida', 'child_description')):
            item = items.get(getattr(line, fk))
            if item is None:
                continue
            for field, value in zip((ida_field, description_field), item):
                if getattr(line, field) != value:
                    wanted[field] = value
        if wanted:
            Line.objects.filter(pk=line.pk).update(**wanted)


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0028_inventory_layer_list_and_detail'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
