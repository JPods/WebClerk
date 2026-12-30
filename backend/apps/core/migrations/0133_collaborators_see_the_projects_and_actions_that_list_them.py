"""Reps, vendors and manufacturers see the projects and Actions that list them (Bill, 2026-12-30: "Reps, vendors,
manufacturers should only see Projects and actions where they are listed in refs.links... These can display in
Kanban and Gantt. We want to collaborate with outside contributors.").

Listed: the login's organization under the role's own key (refs.links.vendor holds vendor organizations), or the
person under refs.links.contact, where a project's people and an Action's assignee are written.

On the stored definitions of project and action:
- a block of one of the three roles that still has the scope shipped before this, or none, is given the rule's;
- on project, a role with no block is given the read-only one that ships, where the definition has the
  customer_view set it reads by (no budget, profit, process or partner comments).
Any other scope is the company's own: it is left alone and printed. The scope shipped to a rep on action compared
refs.links.rep, which holds rep organizations, with the login's own contact id, so it matched nothing a person
could set; that is the one replaced for a rep.

Also on action: the shipped vendor block let a vendor change the Actions where {'assigned_to_id': their contact}.
An Action has no such field (assigned_to is a list of people), so a vendor opening any Action by its id got a
server error. That exact edit scope is replaced by the one meant: the Actions whose assigned_to lists them.
Frozen: the rule is a literal here. Safe to run again.
"""
from django.db import migrations

ROLES = ('rep', 'vendor', 'manufacturer')
MODELS = ('project', 'action')


def listed(role):
    return {'OR': [{f'refs__links__{role}__contains': [{'id': f'$user.org_ids.{role}'}]},
                   {'refs__links__contact__contains': [{'id': '$user.contact_id'}]}]}


def shipped_before(role):
    """The scopes the shipped files gave this role on a project or an Action before the rule."""
    if role == 'rep':
        return [{'refs__links__rep__contains': [{'id': '$user.contact_id'}]}]
    return [{f'refs__links__{role}__contains': [{'id': f'$user.org_ids.{role}'}]}]


NO_SUCH_FIELD = {'assigned_to_id': '$user.contact_id'}
ASSIGNED_TO_THEM = {'assigned_to__contains': [{'id': '$user.contact_id'}]}


def project_block(role):
    return {'view': ['@customer_view'], 'edit': [], 'scope': listed(role), 'edit_scope': {}, 'create': False, 'delete': False}


def as_ruled(key, config):
    """``(config, left)``: the definition's config under the rule, and the roles whose own scope was left alone."""
    access = config.get('access')
    roles = access.get('roles') if isinstance(access, dict) else None
    if not isinstance(roles, dict):
        return config, []
    new, left = dict(roles), []
    for role in ROLES:
        held = roles.get(role)
        if held is None:
            if key == 'project' and 'customer_view' in (access.get('sets') or {}):
                new[role] = project_block(role)
        elif not isinstance(held, dict):
            left.append(role)
        elif 'scope' not in held or held['scope'] in shipped_before(role):
            new[role] = {**held, 'scope': listed(role)}
        elif held['scope'] != listed(role):
            left.append(role)
    if key == 'action':
        for role, held in list(new.items()):
            if isinstance(held, dict) and held.get('edit_scope') == NO_SUCH_FIELD:
                new[role] = {**held, 'edit_scope': dict(ASSIGNED_TO_THEM)}
    return ({**config, 'access': {**access, 'roles': new}} if new != roles else config), left


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for s in Setting.objects.filter(purpose='wc:model', parent_model__in=MODELS).order_by('parent_model', 'pk'):
        if not isinstance(s.config, dict):
            continue
        config, left = as_ruled(s.parent_model, s.config)
        if config != s.config:
            print(f'  core.0133 {s.parent_model}: reps, vendors and manufacturers see the ones that list them')
            Setting.objects.filter(pk=s.pk).update(config=config)
        for role in left:
            print(f"  core.0133 {s.parent_model}: the company's own {role} scope is left alone (Setting {s.pk})")
    from apps.core.services.access import clear_cache
    clear_cache()


class Migration(migrations.Migration):
    dependencies = [('core', '0132_a_reports_record_parameters_are_read')]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
