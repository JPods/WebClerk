"""The verbs: each one's name beside its address (Bill, 2026-11-29).

    manage.py verb_map                    print the mapping as markdown
    manage.py verb_map --json             the same as JSON
    manage.py verb_map --write-document   keep it as the training document Alice reads

The mapping is read from the door's own registry (verbs.VERBS and verbs.COMMANDS), so it is
what the code does, not what someone remembered. Run it again whenever a verb is added.

A verb is written model~verb: the name used in logs, hook names and documents. The address is
where a request goes. They are not synonyms: one is the name, the other is where to send it.
"""
import json

from django.core.management.base import BaseCommand

from apps.core.services import verbs

DOCUMENT_NAME = 'WC Training: Verbs — name and address'

#: The four that every model answers, by HTTP method, with no verb word in the address.
BASIC = (
    ('get', 'GET', '/wcapi/<model>/  or  /wcapi/<model>/<id>/', 'Read a list, or one record.'),
    ('new', 'POST', '/wcapi/<model>/', 'Make a record and return it with its id. With a parent, make it under that record.'),
    ('save', 'PUT or PATCH', '/wcapi/<model>/<id>/', 'Save changes to a record.'),
    ('delete', 'DELETE', '/wcapi/<model>/<id>/', 'Delete a record.'),
)

#: Said here where the command's own code does not say it in its first line.
WHAT = {
    'from_contact': 'An organization takes its party values (name, address, phone) from one of its contacts.',
    'hold': 'Hold a record for editing so two people do not edit it at once. Writes nothing to the record.',
    'release': 'Let go of an edit hold.',
    'journal_preview': 'Show the journal entry this document would make. Writes nothing.',
    'adjustment_preview': 'Show what completing an inventory adjustment would move and post. Writes nothing.',
    'lock': 'A person locks a document against change.',
    'unlock': 'An admin or superuser lifts a lock.',
    'parade_feedback': "Record Keep, Modify or Don't need on a layout or a report from the parade.",
    'pay': 'Take a payment through the payment provider.',
    'refund': 'Refund a payment through the payment provider.',
    'spread': "Spread a receipt's charges (freight, duty, handling) onto its lines.",
    'unjournalize': 'Reverse a posted journal entry. Kept on the record, and conspicuous.',
    'force_balance': 'Balance a posted journal entry with an adjusting row. The record keeps who and why.',
    'totals': "What a document's unsaved edits will total. Writes nothing.",
    'complete': 'The document is finished: a work order moves its stock, all or nothing; an order closes.',
}


def _what(spec: dict) -> str:
    base = spec.get('base')
    doc = (getattr(base, '__doc__', None) or '').strip().split('\n\n')[0]
    return ' '.join(doc.split())[:200]


def rows() -> list:
    """[{verb, models, method, address, what, needs_record}] for every command, then the four basics."""
    by_verb = {}
    for (model, verb), spec in verbs.COMMANDS.items():
        entry = by_verb.setdefault(verb, {'verb': verb, 'models': [], 'what': '', 'needs_record': spec.get('needs_record', True),
                                          'public': bool(spec.get('public'))})
        entry['models'].append(model)
        entry['what'] = WHAT.get(verb) or entry['what'] or _what(spec)
    out = []
    for verb in sorted(by_verb):
        e = by_verb[verb]
        e['models'].sort()
        e['method'] = 'POST'
        model = e['models'][0] if len(e['models']) == 1 else '<model>'
        e['address'] = (f'/wcapi/{model}/<id>/{verb}/' if e['needs_record'] else f'/wcapi/{model}/_{verb}/<provider>/')
        out.append(e)
    return out


def _models(names: list) -> str:
    return 'every model' if len(names) > 20 else ', '.join(names)


def markdown() -> str:
    lines = [
        '# Verbs: name and address',
        '',
        'A verb is written `model~verb`. That is its **name**: what a log, a hook and a refusal call it.',
        'The **address** is where a request goes. In an address the position says which part is the verb.',
        'In the code the verb is the plain word (`ship`). On screen a person reads plain words ("Ship").',
        '',
        '`order.pack` would be a field called pack on an order. `order~pack` is the verb.',
        '',
        '## The four every model answers',
        '',
        '| Name | Method | Address | What it does |',
        '|---|---|---|---|',
    ]
    for verb, method, address, what in BASIC:
        lines.append(f'| `<model>~{verb}` | {method} | `{address}` | {what} |')
    lines += ['', '## Commands', '',
              'A command does more than a save: it moves stock, makes other records, or closes something.',
              '', '| Name | Address | On | What it does |', '|---|---|---|---|']
    for e in rows():
        name = f'`<model>~{e["verb"]}`' if len(e['models']) > 1 else f'`{e["models"][0]}~{e["verb"]}`'
        lines.append(f'| {name} | `POST {e["address"]}` | {_models(e["models"])} | {e["what"]} |')
    lines += ['', '## For someone who knows Django', '',
              '- `order.save()` in Python is the model\'s own method. It does not pass the door: no access check, no hooks, no log.',
              '- `order~save` is the door\'s verb: it checks who is asking, locks the record, runs the hooks, writes the log.',
              '- A document made from a document is `to_<model>` (`quote~to_order`).',
              '- A record added under another is `new` with a parent, not a verb of its own.',
              '']
    return '\n'.join(lines)


class Command(BaseCommand):
    help = "The verbs: each one's model~verb name beside its address"

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--write-document', action='store_true',
                            help=f'Create or update the training document "{DOCUMENT_NAME}".')

    def handle(self, *args, **o):
        if o['json']:
            basic = [dict(zip(('verb', 'method', 'address', 'what'), b)) for b in BASIC]
            self.stdout.write(json.dumps({'basic': basic, 'commands': rows()}, indent=2))
            return
        text = markdown()
        if not o['write_document']:
            self.stdout.write(text)
            return
        from apps.core.services.new import new_record
        from apps.core.services.save import Actor, save_record
        from apps.docs.models import Document
        from django.db import transaction
        actor = Actor.system(source='verb_map')
        doc = Document.objects.filter(name=DOCUMENT_NAME).order_by('id').first()
        if doc is not None and doc.body == text and doc.status == 'active':
            self.stdout.write(f'Document {doc.pk} is already current.')
            return
        # One transaction: a refused save must not leave the empty record `new` made.
        with transaction.atomic():
            if doc is None:
                made = new_record(actor, 'document', {})
                pk = getattr(made, 'obj_id', None) or getattr(getattr(made, 'obj', None), 'pk', None) or made.get('id')
                doc = Document.objects.get(pk=pk)
            save_record(actor, {'id': doc.pk, 'version': doc.version, 'name': DOCUMENT_NAME, 'body': text,
                                'description': 'Every verb: its model~verb name, its address, and what it does. Made by manage.py verb_map.',
                                'status': 'active', 'confidential': 'internal', 'security_level': 1},
                        model_key='document', server_set={'mime_type': 'text/markdown'})
        self.stdout.write(self.style.SUCCESS(f'Wrote document {doc.pk}: {DOCUMENT_NAME}'))
