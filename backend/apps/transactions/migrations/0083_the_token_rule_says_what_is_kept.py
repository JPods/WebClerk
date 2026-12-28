"""An installed Setting wc:cash_gateway says of a card payment what the shipped one says since 2026-12-27 (Bill, Q774
and Q778): config.token_rule, what a Cash keeps and what it never keeps. An upgrade does not load that Setting again.

Only a token_rule that is word for word one an earlier version shipped is changed; one the company wrote or edited stays,
and is counted. Nothing in the program reads it: it is a statement for people. The next step (sync 0018) moves it to the
Spreedly Connection. Frozen: the texts are literals. A second run finds nothing. Backwards nothing changes.
"""
from django.db import migrations

NEVER = ['card_number', 'cvv', 'full_token', 'pm_token', 'brand', 'exp_month', 'exp_year', 'fingerprint',
         'replayable_credentials']
NEW = {
    'store': ['last4', 'gateway_transaction_id', 'gateway_payment_intent_id', 'refunds.event_id', 'auth_code'],
    'never_store': NEVER,
    'note': "WC3 keeps a card payment's last four digits, the gateway's references to the transaction and its "
            "authorization code. The card's own token, type, expiry and fingerprint stay with the gateway. Card data "
            "never enters WC3.",
}
SHIPPED_BEFORE = (
    {
        'store': ['pm_token', 'last4', 'brand', 'exp_month', 'exp_year', 'fingerprint'],
        'never_store': ['card_number', 'cvv', 'full_token', 'replayable_credentials'],
        'note': "Token in a token. WC3 stores a reference to Spreedly's token. Card data never enters WC3.",
    },
    {
        'store': ['last4', 'gateway_transaction_id', 'gateway_payment_intent_id', 'refunds.event_id'],
        'never_store': NEVER,
        'note': "WC3 keeps a card payment's last four digits and the gateway's references to the transaction. The "
                "card's own token, type, expiry and fingerprint stay with the gateway. Card data never enters WC3.",
    },
)


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:cash_gateway'):
        rule = setting.config.get('token_rule') if isinstance(setting.config, dict) else None
        if rule in SHIPPED_BEFORE:
            Setting.objects.filter(pk=setting.pk).update(config={**setting.config, 'token_rule': NEW})
        elif rule is not None and rule != NEW:
            print(f'  transactions.0083: Setting {setting.pk} (wc:cash_gateway): token_rule is the company\'s own and is left')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0082_a_cash_keeps_no_card_details')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
