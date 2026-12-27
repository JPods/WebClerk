"""What a rep sees and changes (Q732, Q739, Q741, Q626, Q571, Q624; 2026-12-26).

Documents: a rep saw a quote, order or invoice when they were the rep on it AND on its customer; now on
it OR on its customer. They change one when they are the rep on it; it was on both (Q739).
Reports: with no role block on the Report definition a rep's menu could not ask which reports there
are; it is given the block that ships, view only. Which reports is the company profile's
config.reports.rep_single_record (services/report_access.py).
Figures: a rep views cost and margin, and edits no cost, margin, commission or freight cost (Q742). A view list that points at
a copy of 'all' the rule narrowed points at 'all' again; an edit list that points at 'all' or such a copy
points at one without the three (access.as_ruled's own two steps).
Invoices: a rep changes none. The edit list that shipped (status, refs.tags) is emptied.

Only what shipped is changed. A block, a scope, a set or a list a company wrote for itself is left alone
and printed; the server holds a rep to the two last rules whatever a stored list says
(access.model_access). Safe to run again.
"""
from django.db import migrations

ON_BOTH = {'rep_id__in': '$user.org_ids.rep', 'customer__rep_id__in': '$user.org_ids.rep'}
ON_DOCUMENT = {'rep_id__in': '$user.org_ids.rep'}
ON_EITHER = {'OR': [{'rep_id__in': '$user.org_ids.rep'}, {'customer__rep_id__in': '$user.org_ids.rep'}]}
REPORT_BLOCK = {'view': ['@all'], 'edit': [], 'scope': {}, 'edit_scope': {}, 'create': False, 'delete': False}


def _roles(config):
    access = config.get('access')
    roles = access.get('roles') if isinstance(access, dict) else None
    return roles if isinstance(roles, dict) else None


def _with_rep(config, block):
    return {**config, 'access': {**config['access'], 'roles': {**_roles(config), 'rep': block}}}


def rep_sees_documents(config):
    """A quote, order or invoice definition's config with the rep's scope and edit scope widened; each is
    unchanged when it is not the one that shipped."""
    held = (_roles(config) or {}).get('rep')
    if not isinstance(held, dict):
        return config
    new = dict(held)
    if held.get('scope') == ON_BOTH:
        new.update(scope=ON_EITHER, edit_scope=held.get('edit_scope') or ON_DOCUMENT)
    if new.get('edit_scope') == ON_BOTH:
        new['edit_scope'] = ON_DOCUMENT
    return config if new == held else _with_rep(config, new)


def rep_lists_reports(config):
    """A Report definition's config with the rep's block; unchanged when it has no roles, or a rep block."""
    roles = _roles(config)
    if roles is None or 'rep' in roles:
        return config
    return _with_rep(config, REPORT_BLOCK)


SHIPPED_INVOICE_EDITS = {'refs.tags', 'status'}


def rep_changes_no_invoice(config):
    """An invoice definition's config with the shipped rep edit list emptied."""
    held = (_roles(config) or {}).get('rep')
    if not isinstance(held, dict) or not held.get('edit') or not set(held['edit']) <= SHIPPED_INVOICE_EDITS:
        return config
    return _with_rep(config, {**held, 'edit': []})


#: Where a definition has no 'all' set to read the figures from: a model's cost and margin fields.
FIGURE_FIELDS = {'item': ['cost', 'margin_pct', 'margin_velocity'],
                 **{k: ['cost'] for k in ('order', 'quote', 'invoice', 'order_line', 'quote_line', 'invoice_line')}}


def rep_figures(key, config):
    """``(config, left)``: a definition's config with the rep's lists pointed as ruled; ``left`` is
    {'view': [...], 'edit': [...]}, the entries a company wrote itself that differ from the ruling: a view
    list without every cost and margin, and edit entries that still reach a figure."""
    from apps.core.services.access import expand_sets, figure_kind, figures_held_from, is_held, rules_own_set, without_company_figures
    held = (_roles(config) or {}).get('rep')
    if not isinstance(held, dict):
        return config, {}
    sets = config['access'].get('sets') or {}

    def releases(p):
        return isinstance(p, str) and p.startswith('@') and 'all' in sets and (p == '@all' or rules_own_set(p[1:]) == 'all')
    view, edit = (held.get(k) if isinstance(held.get(k), list) else [] for k in ('view', 'edit'))
    # The log of the costs an agent set (cost.log) is the staff's list of what to check, not a cost.
    figures = [p for p in sets.get('all') or FIGURE_FIELDS.get(key, []) if figure_kind(p, key) in ('cost', 'margin') and p != 'cost.log']
    if key == 'item' and view == ['@sales_view']:           # as it shipped: a set without them
        view = [*view, *(p for p in figures if p not in (sets.get('sales_view') or []))]
    left = {}
    seen = expand_sets(view, sets)
    if view and not any(releases(p) for p in view) and any(p not in seen for p in figures):
        left['view'] = view
    may_not = figures_held_from('rep', key, 'edit')
    own = [p for p in edit if not releases(p)]
    reach = [p for p in own if any(is_held(leaf, key, may_not) for leaf in expand_sets([p], sets))]
    if reach:
        left['edit'] = reach
    new = dict(held)
    if view:
        new['view'] = ['@all' if releases(p) else p for p in view]
    if any(releases(p) for p in edit):
        # Made again from 'all', so an edit set older than a leaf learns it. An admin holds 'all' here
        # beside the rep, so that set is copied and never cut.
        ruled = without_company_figures(key, {'sets': sets, 'roles': {'admin': {'view': ['@all']}, 'rep': {'edit': ['@all']}}})[0]
        pointer = ruled['roles']['rep']['edit'][0]
        new['edit'] = [pointer if releases(p) else p for p in edit]
        sets = {**sets, pointer[1:]: ruled['sets'][pointer[1:]]}
    config = _with_rep(config, new)
    used = {p for b in _roles(config).values() if isinstance(b, dict) for k in ('view', 'edit') for p in b.get(k) or [] if isinstance(p, str)}
    sets = {name: members for name, members in sets.items() if f'@{name}' in used or rules_own_set(name) != 'all'}
    if sets:
        config = {**config, 'access': {**config['access'], 'sets': sets}}
    return config, left


STEPS = {'quote': (rep_sees_documents,), 'order': (rep_sees_documents,),
         'invoice': (rep_sees_documents, rep_changes_no_invoice), 'report': (rep_lists_reports,)}


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__gt='').order_by('parent_model'):
        key = s.parent_model.lower()
        if not isinstance(s.config, dict) or _roles(s.config) is None:
            continue
        config, left = rep_figures(key, s.config)
        for step in STEPS.get(key, ()):
            config = step(config)
        if config != s.config:
            print(f'  core.0119 {key}: the rep block is brought to the shipped rule')
            Setting.objects.filter(pk=s.pk).update(config=config)
        if 'view' in left:
            print(f"  core.0119 {key}: the rep view list is left as the company wrote it; a rep views cost and margin where it names them")
        for entry in left.get('edit', ()):
            print(f"  core.0119 {key}: the company's own rep edit entry {entry} is left alone; the server saves no cost, margin, commission or freight cost from it")
        held = _roles(config).get('rep')
        if key in STEPS and isinstance(held, dict):
            if key == 'report' and held != REPORT_BLOCK:
                print(f"  core.0119 report: the company's own rep block is left alone (Setting {s.pk})"
                      + ('' if 'scope' in held else '; it names no scope, so a rep is shown no report'))
            if key != 'report' and held.get('scope') != ON_EITHER:
                print(f"  core.0119 {key}: the company's own rep scope is left alone (Setting {s.pk})")
            if key == 'invoice' and held.get('edit'):
                print(f"  core.0119 invoice: the company's own rep edit list is left alone; the server saves no invoice from it (Setting {s.pk})")
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0118_tools_that_write_settings_or_sample_data')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
