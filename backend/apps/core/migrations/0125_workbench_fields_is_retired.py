"""The Setting wc:workbench_fields goes (Bill, 2026-12-28, Q802): no screen reads it. A model's columns are in
config.layout of its definition.

A row is removed only when it holds what `setting_workbench` wrote, or nothing: id with the model's first three
CharFields for the list, and every field name for the detail. The model has gained and lost fields since, so the
lists are compared by shape: field names as plain strings and no other key. Anything else is the company's: it
stays, is printed, and is read by nothing. The purpose also leaves the rep's list of Settings, when that list is
the one that shipped (0112).
"""
from django.db import migrations

PURPOSE = 'wc:workbench_fields'
SHIPPED_REP_LIST = ['wc:model', 'wc:company_profile', 'wc:ui', 'wc:dd_card', 'wc:system', 'wc:page_help',
                    'wc:db_defaults', 'wc:model_related', PURPOSE]


def as_generated(config):
    """Whether the command wrote it and nobody changed it."""
    if not config:
        return True
    if not isinstance(config, dict) or set(config) != {'list', 'detail'}:
        return False
    listed, detail = config['list'], config['detail']
    if not all(isinstance(names, list) and all(isinstance(n, str) for n in names) for names in (listed, detail)):
        return False
    # The command listed id, then CharFields in the model's own order, which is the detail's order.
    places = [detail.index(n) for n in listed[1:] if n in detail]
    return listed[:1] == ['id'] and len(listed) <= 4 and len(places) == len(listed) - 1 and places == sorted(places)


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    removed = 0
    for s in list(Setting.objects.filter(purpose=PURPOSE).order_by('pk')):
        if as_generated(s.config) and not any((s.prefs or {}).values()):      # a new row's prefs are all empty
            Setting.objects.filter(pk=s.pk).delete()
            removed += 1
        else:
            print(f'  core.0125 Setting {s.pk} ({PURPOSE}, {s.parent_model}): changed by the company, left as it is; '
                  'nothing reads it')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__iexact='setting'):
        config = s.config if isinstance(s.config, dict) else {}
        try:
            scope = config['access']['roles']['rep']['scope']
            named = scope['purpose__in']
        except (KeyError, TypeError):
            continue
        if named == SHIPPED_REP_LIST:
            scope['purpose__in'] = SHIPPED_REP_LIST[:-1]
            Setting.objects.filter(pk=s.pk).update(config=config)
            print(f'  core.0125 Setting {s.pk}: a rep is no longer given {PURPOSE}')
        elif isinstance(named, list) and PURPOSE in named:
            print(f"  core.0125 Setting {s.pk}: the company's own rep list still names {PURPOSE}; it admits no row")
    if removed:
        print(f'  core.0125 {PURPOSE}: {removed} generated Setting(s) removed')
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0124_document_purposes_uploads_send')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
