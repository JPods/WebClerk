"""Seed the cash gateway Setting record.

Creates a Setting with purpose='wc:cash_gateway' that holds:
  - config.gateway[] — the manual accounts money is taken into (checking, check)
  - config.token_rule — what WC3 stores vs never stores
  - config.currency — installation default

Card payments are not named here. They go through the one Spreedly Connection in use
(seed_connections: conn-pay-spreedly), which holds its keys and its test mode.

Usage: ./manage.py seed_cash_gateway
"""
from django.core.management.base import BaseCommand
from apps.core.models.setting import Setting


CASH_GATEWAY_CONFIG = {
    "gateway": [
        {
            "name": "wellsfargo_checking",
            "type": "manual",
            "account": "Wells Fargo Business Checking",
            "gl_account": "",
            "is_default": True,
        },
        {
            "name": "check",
            "type": "manual",
            "account": "Business checks",
            "gl_account": "",
            "is_default": False,
        },
    ],
    "token_rule": {
        "store": ["last4", "gateway_transaction_id", "gateway_payment_intent_id", "refunds.event_id",
                  "auth_code"],
        "never_store": ["card_number", "cvv", "full_token", "pm_token", "brand", "exp_month", "exp_year", "fingerprint",
                        "replayable_credentials"],
        "note": "WC3 keeps a card payment's last four digits, the gateway's references to the transaction and its "
                "authorization code. "
                "The card's own token, type, expiry and fingerprint stay with the gateway. Card data never enters WC3.",
    },
    "currency": "USD",
}


class Command(BaseCommand):
    help = "Seed the cash gateway Setting record"

    def handle(self, *args, **options):
        setting, created = Setting.authorized_get_or_create(
            purpose='wc:cash_gateway',
            parent_model='setting',
            defaults={
                'ida': 'cash-gateway',
                'config': CASH_GATEWAY_CONFIG,
            },
        )

        if created:
            self.stdout.write(self.style.SUCCESS(f"Created cash_gateway Setting #{setting.id}"))
            self.stdout.write("Seeded gateways:")
            for gw in CASH_GATEWAY_CONFIG['gateway']:
                default = " (default)" if gw.get('is_default') else ""
                self.stdout.write(f"  - {gw['name']} [{gw['type']}]{default}")
            self.stdout.write("\nCard payments: enter the keys on the Spreedly Connection (Workflow > Keys), "
                              "then set its status to active.")
        else:
            config = setting.config or {}
            for key, val in CASH_GATEWAY_CONFIG.items():
                if key == 'gateway':
                    if 'gateway' not in config:
                        config['gateway'] = val
                elif key not in config:
                    config[key] = val
                elif isinstance(val, dict) and isinstance(config[key], dict):
                    for k, v in val.items():
                        if k not in config[key]:
                            config[key][k] = v
            setting.config = config
            setting.save(update_fields=['config'])
            self.stdout.write(self.style.SUCCESS(f"Updated cash_gateway Setting #{setting.id} (merged new keys)"))
