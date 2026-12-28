"""The three agent logins of an installation, Alice, Andi and Athena, are marked as such.

The doors that open for one agent only (clearing a held document, approving an import, reporting
the server's readings) compared the login's email with .env, and an address can be moved from one
contact to another. They now read config.agent = {"key": ...} on the contact
(core/services/agent_logins.py). A new installation gets it from sync_agent_logins; here an
installed one gets it for the contact that has the address .env gives the agent.

Nothing is guessed: a contact at that address whose role is not 'agent', or that is a superuser or
not active, is not marked, and the migration says so. Until `manage.py sync_agent_logins` has been
run there, that agent's doors stay shut. A second run finds nothing to do.

Every session of a login it marks is ended: before the mark, whoever moved the address and set a
password could be signed in there, and that session would now open the agent's doors.
"""
from django.conf import settings
from django.db import migrations

AGENTS = {'alice': 'ALICE_WC_EMAIL', 'andi': 'ANDI_WC_EMAIL', 'athena': 'ATHENA_WC_EMAIL'}


def mark(apps, schema_editor):
    Contact = apps.get_model('core', 'Contact')
    if not Contact.objects.exists():
        return                                   # a new database: sync_agent_logins makes them
    Outstanding = apps.get_model('token_blacklist', 'OutstandingToken')
    Blacklisted = apps.get_model('token_blacklist', 'BlacklistedToken')
    marked, already, ended = 0, 0, 0
    for key, name in AGENTS.items():
        if Contact.objects.filter(config__agent__key=key).exists():
            already += 1
            continue
        address = (getattr(settings, name, '') or '').strip()
        contact = Contact.objects.filter(email__iexact=address).first() if address else None
        if contact is None:
            print(f'\n  core.0123: {key} not marked: '
                  + (f'no contact has the address in {name}' if address else f'{name} is not in .env')
                  + '. Run manage.py sync_agent_logins.', end='')
            continue
        if contact.role != 'agent' or contact.is_superuser or not contact.is_active:
            print(f'\n  core.0123: {key} NOT marked: contact #{contact.pk} has the address in {name} but is not an '
                  f'agent login (role {contact.role or "none"}, superuser {contact.is_superuser}, active '
                  f'{contact.is_active}). Look at that contact, then run manage.py sync_agent_logins.', end='')
            continue
        Contact.objects.filter(pk=contact.pk).update(config={**(contact.config or {}), 'agent': {'key': key}})
        held = Outstanding.objects.filter(user_id=contact.pk, blacklistedtoken__isnull=True)
        ended += len(Blacklisted.objects.bulk_create([Blacklisted(token=t) for t in held]))
        marked += 1
    print(f'\n  core.0123: agent logins marked {marked}, already marked {already}, of {len(AGENTS)}; '
          f'sessions ended {ended}.', end=' ')


class Migration(migrations.Migration):

    dependencies = [('core', '0122_internal_leaves_stay_inside'),
                    ('token_blacklist', '0013_alter_blacklistedtoken_options_and_more')]

    operations = [migrations.RunPython(mark, migrations.RunPython.noop)]
