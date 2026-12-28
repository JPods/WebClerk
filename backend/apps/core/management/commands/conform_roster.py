"""Rewrite stored assigned_to rosters to {id, ida, attention, org_id, email, role}, once.

Bill, 2026-11-28: a person is "assigned by attention, with ida and id". A roster entry held
``name`` (first and last name); it now holds ``attention`` and ``ida``, read from the contact.
The save door writes the new shape from then on; this rewrites the rosters already stored.

    manage.py conform_roster            # lists what it would change
    manage.py conform_roster --apply --backup <file>    # saves each action through the door

The action definition's access lists name a roster's leaves (assigned_to.name), and a leaf a role
is not given is not shown to it. So the definition is rewritten too, first: assigned_to.name
becomes assigned_to.attention and assigned_to.ida is added wherever assigned_to.id is listed.

An entry with no id keeps the name it had, as its attention; the door resolves it when exactly
one contact has that attention. An entry that is not a roster person (an approval's signoff row,
which carries contact_id) is listed and left alone.
"""
from django.core.management.base import BaseCommand

from apps.core.services import named_backup
from common.schemas.action_aspects import AssignedPerson

TAKEN = tuple(AssignedPerson.model_fields)


def conformed(roster):
    """The roster in the new keys, or None when it is not a list of roster people."""
    if not isinstance(roster, list):
        return None
    out = []
    for entry in roster:
        if not isinstance(entry, dict) or 'contact_id' in entry:
            return None
        person = {k: entry[k] for k in TAKEN if k in entry}
        if not person.get('attention') and entry.get('name'):
            person['attention'] = entry['name']
        out.append(person)
    return out


OLD_LEAF, NEW_LEAF, ID_LEAF, IDA_LEAF = 'assigned_to.name', 'assigned_to.attention', 'assigned_to.id', 'assigned_to.ida'


def conformed_leaves(leaves):
    """A list of an action's leaves with the roster's new leaves, kept in order."""
    out = [NEW_LEAF if leaf == OLD_LEAF else leaf for leaf in leaves]
    if ID_LEAF in out and IDA_LEAF not in out:
        out.insert(out.index(ID_LEAF) + 1, IDA_LEAF)
    return list(dict.fromkeys(out))


def conformed_access(access):
    """An action definition's access ({sets, roles}) with the roster's new leaves."""
    import copy
    access = copy.deepcopy(access or {})
    for name, members in (access.get('sets') or {}).items():
        if isinstance(members, list):
            access['sets'][name] = conformed_leaves(members)
    for block in (access.get('roles') or {}).values():
        for kind in ('view', 'edit'):
            if isinstance(block, dict) and isinstance(block.get(kind), list):
                block[kind] = conformed_leaves(block[kind])
    return access


def is_conformed(roster) -> bool:
    return isinstance(roster, list) and all(
        isinstance(e, dict) and set(e) == set(TAKEN) and (not e.get('id') or e.get('ida')) for e in roster)


class Command(BaseCommand):
    help = "Rewrite stored assigned_to rosters to {id, ida, attention, org_id, email, role}."

    def add_arguments(self, parser):
        named_backup.add_arguments(parser)

    def handle(self, *args, **opts):
        from apps.core.models import Setting
        from apps.core.models.action import Action
        from apps.core.services.save import Actor, Refused, save_record

        apply = named_backup.asked_to_apply(self, opts)
        definition = Setting.objects.filter(ida='wc-model-action').first()
        access = (definition.config or {}).get('access') if definition else None
        stale_access = bool(access) and conformed_access(access) != access
        self.stdout.write('the action definition names the old roster leaves' if stale_access
                          else 'the action definition names the roster leaves as they are now')
        todo, left = [], []
        for pk, roster in Action.objects.values_list('pk', 'assigned_to').order_by('pk'):
            if not roster or is_conformed(roster):                # nobody assigned, or already in the new keys
                continue
            new = conformed(roster)
            (left if new is None else todo).append((pk, new))
        for pk, _ in left:
            self.stdout.write(f"action #{pk}: not a roster of people, left alone")
        if not apply:
            self.stdout.write(f"{len(todo)} roster(s) to rewrite, {len(left)} left alone.")
            named_backup.say_how(self)
            return
        actor = Actor.system(source='conform_roster')
        if stale_access:
            config = {**definition.config, 'access': conformed_access(access)}
            save_record(actor, {'id': definition.pk, 'version': definition.version, 'config': config}, model_key='setting')
            self.stdout.write('the action definition rewritten')
        saved = 0
        for pk, new in todo:
            try:
                save_record(actor, {'id': pk, 'assigned_to': new}, model_key='action')
                saved += 1
            except Refused as e:
                self.stdout.write(f"action #{pk}: refused, {e}")
        self.stdout.write(f"{saved} of {len(todo)} rewritten, {len(left)} left alone.")
