"""Rewrite stored assigned_to rosters to {id, ida, attention, org_id, email, role}, once.

Bill, 2026-11-28: a person is "assigned by attention, with ida and id". A roster entry held
``name`` (first and last name); it now holds ``attention`` and ``ida``, read from the contact.
The save door writes the new shape from then on; this rewrites the rosters already stored.

    manage.py conform_roster            # lists what it would change
    manage.py conform_roster --apply    # saves each action through the door

An entry with no id keeps the name it had, as its attention; the door resolves it when exactly
one contact has that attention. An entry that is not a roster person (an approval's signoff row,
which carries contact_id) is listed and left alone.
"""
from django.core.management.base import BaseCommand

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


def is_conformed(roster) -> bool:
    return isinstance(roster, list) and all(
        isinstance(e, dict) and set(e) == set(TAKEN) and (not e.get('id') or e.get('ida')) for e in roster)


class Command(BaseCommand):
    help = "Rewrite stored assigned_to rosters to {id, ida, attention, org_id, email, role}."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Save them; without it, only list.')

    def handle(self, *args, **opts):
        from apps.core.models.action import Action
        from apps.core.services.save import Actor, Refused, save_record

        todo, left = [], []
        for pk, roster in Action.objects.values_list('pk', 'assigned_to').order_by('pk'):
            if not roster or is_conformed(roster):                # nobody assigned, or already in the new keys
                continue
            new = conformed(roster)
            (left if new is None else todo).append((pk, new))
        for pk, _ in left:
            self.stdout.write(f"action #{pk}: not a roster of people, left alone")
        if not opts['apply']:
            self.stdout.write(f"{len(todo)} roster(s) to rewrite, {len(left)} left alone. Run with --apply to save them.")
            return
        actor = Actor.system(source='conform_roster')
        saved = 0
        for pk, new in todo:
            try:
                save_record(actor, {'id': pk, 'assigned_to': new}, model_key='action')
                saved += 1
            except Refused as e:
                self.stdout.write(f"action #{pk}: refused, {e}")
        self.stdout.write(f"{saved} of {len(todo)} rewritten, {len(left)} left alone.")
