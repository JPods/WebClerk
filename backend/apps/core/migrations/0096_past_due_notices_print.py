"""The past-due notices print on customer statements, one for each age group (Bill, 2026-12-20, Q412:
yes to one notice per age group, worded for that group, and none when nothing is past due).

0095 wrote them `held`. The hold comes off every rule, and the over-90 notice, as 0095 wrote it, gains the
no-shipping sentence; a notice a company has reworded keeps its words. The company profile's
receivables.messages goes: a second set of the same notices, printed by nothing, that threatened to stop
shipping at 31 days. The wording lives on the Statement report, config.statement.comments.
"""
from django.db import migrations

FINAL = ('FINAL NOTICE: Your account is over 90 days past due. '
         'Immediate payment is required to avoid collection action.')
FINAL_NO_SHIPPING = ('FINAL NOTICE: Your account is over 90 days past due. '
                     'No further orders will be shipped until we receive payment in full. '
                     'Immediate payment is required to avoid collection action.')


def released(config):
    """A report's config with no held notice; the rest as it was."""
    statement = (config or {}).get('statement') or {}
    if not any('held' in rule for rule in statement.get('comments') or []):
        return config
    return {**config, 'statement': {**statement, 'comments': [
        {**{k: v for k, v in rule.items() if k != 'held'},
         **({'text': FINAL_NO_SHIPPING} if rule.get('text') == FINAL else {})}
        for rule in statement['comments']]}}


def without_messages(config):
    """A company profile's config without receivables.messages."""
    receivables = (config or {}).get('receivables') or {}
    if 'messages' not in receivables:
        return config
    return {**config, 'receivables': {k: v for k, v in receivables.items() if k != 'messages'}}


def forward(apps, schema_editor):
    for rows, change in ((apps.get_model('core', 'Report').objects.all(), released),
                         (apps.get_model('core', 'Setting').objects.filter(purpose='wc:company_profile'),
                          without_messages)):
        for row in rows:
            config = change(row.config)
            if config != row.config:
                type(row).objects.filter(pk=row.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('core', '0095_statement_lines_and_notices')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
