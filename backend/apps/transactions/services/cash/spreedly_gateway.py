"""Cash gateway integration via Spreedly.

Spreedly is a universal payment aggregator. One integration, 100+ gateways.
Users configure their own gateway (Stripe, PayPal, Braintree, etc.) in Settings.
WC3 talks to Spreedly; Spreedly talks to the gateway.

TOKEN RULE (established 2026-08-05):
  WC3 stores ONLY: gateway reference ID (pm_xxx), last4, brand, exp.
  NEVER: card number, CVV, full token, or anything replayable.
  The gateway's client-side SDK (iframe) collects card data.
  Our HTML/JS never touches card data. Token in a token.
"""

import logging
import requests
from decimal import Decimal
from django.utils import timezone

logger = logging.getLogger(__name__)


class SpreedlyService:
    """Universal cash gateway via Spreedly."""

    BASE = "https://core.spreedly.com/v1"

    def __init__(self, env_key: str, access_secret: str, gateway_token: str):
        self.env_key = env_key
        self.access_secret = access_secret
        self.gateway_token = gateway_token

    @classmethod
    def from_gateway(cls, gateway_name: str = ''):
        """Build from a gateway entry in the cash_gateway Setting.

        Looks up the named gateway in config.gateway[], follows connection_id
        to a Connection record that holds Spreedly credentials.
        If no name given, uses the first Spreedly-type gateway found.
        """
        from apps.core.models.setting import Setting
        try:
            setting = Setting.objects.get(purpose='wc:cash_gateway')
        except Setting.DoesNotExist:
            raise RuntimeError("No cash_gateway Setting found. Run: manage.py seed_cash_gateway")

        cfg = setting.config or {}
        gateways = cfg.get('gateway', [])

        entry = None
        for gw in gateways:
            if gateway_name and gw.get('name') == gateway_name:
                entry = gw
                break
            if not gateway_name and gw.get('type') == 'spreedly':
                entry = gw
                break

        if not entry or entry.get('type') != 'spreedly':
            raise RuntimeError("No Spreedly gateway configured")

        conn_id = entry.get('connection_id')
        if not conn_id:
            raise RuntimeError(
                f"Gateway '{entry['name']}' has no connection_id — "
                "configure a Connection with Spreedly credentials"
            )

        from apps.sync.models.connection import Connection
        try:
            conn = Connection.objects.get(pk=conn_id, is_active=True)
        except Connection.DoesNotExist:
            raise RuntimeError(f"Connection {conn_id} not found or inactive")

        # encryption.credentials: client_id = Spreedly environment key, client_secret =
        # access secret, token = gateway token (apps/sync/models/connection_pydantic.py).
        from apps.sync.services.connections import credentials
        creds = credentials(conn)
        env_key = creds.get('client_id', '')
        access_secret = creds.get('client_secret', '')
        gateway_token = creds.get('token', '')

        if not env_key or not access_secret:
            raise RuntimeError("Spreedly credentials not configured in Connection")
        if not gateway_token:
            raise RuntimeError("No gateway_token configured in Connection")

        return cls(env_key, access_secret, gateway_token)

    @classmethod
    def from_settings(cls):
        """Backward-compatible wrapper — delegates to from_gateway()."""
        return cls.from_gateway()

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        """Make authenticated request to Spreedly API. The path can hold the gateway's token, and requests puts
        the path in the text of its errors: neither is logged, raised or kept."""
        does = path.rsplit('/', 1)[-1].removesuffix('.json') if path.startswith('/gateways/') else path
        try:
            resp = requests.request(
                method,
                f"{self.BASE}{path}",
                auth=(self.env_key, self.access_secret),
                json=body,
                headers={"Content-Type": "application/json"},
                timeout=30,
            )
            data = resp.json()
        except requests.RequestException as e:
            logger.error('Spreedly %s %s: no answer that could be read (%s)', method, does, type(e).__name__)
            raise GatewayUnanswered(f'The gateway gave no answer that could be read ({type(e).__name__}).') from None
        if resp.status_code >= 400:
            errors = data.get('errors', [])
            msg = self._without_keys(errors[0].get('message', resp.text) if errors else resp.text)
            logger.error('Spreedly %s %s → %s: %s', method, does, resp.status_code, msg)
            raise SpreedlyError(msg, status_code=resp.status_code)
        return data

    def _without_keys(self, text: str) -> str:
        for key in (self.gateway_token, self.access_secret):
            text = text.replace(key, '[key removed]') if key else text
        return text

    # ── Transactions ─────────────────────────────────────────────────

    def purchase(self, payment_method_token: str, amount_cents: int,
                 currency: str = "USD", order_id: str = "",
                 retain: bool = True) -> dict:
        """Authorize + capture in one step."""
        body = {
            "transaction": {
                "payment_method_token": payment_method_token,
                "amount": amount_cents,
                "currency_code": currency,
                "order_id": order_id,
                "retain_on_success": retain,
            }
        }
        return self._request("POST", f"/gateways/{self.gateway_token}/purchase.json", body)

    def authorize(self, payment_method_token: str, amount_cents: int,
                  currency: str = "USD", order_id: str = "",
                  retain: bool = True) -> dict:
        """Authorize only — capture later."""
        body = {
            "transaction": {
                "payment_method_token": payment_method_token,
                "amount": amount_cents,
                "currency_code": currency,
                "order_id": order_id,
                "retain_on_success": retain,
            }
        }
        return self._request("POST", f"/gateways/{self.gateway_token}/authorize.json", body)

    def capture(self, transaction_token: str, amount_cents: int | None = None) -> dict:
        """Capture a prior authorization. Omit amount for full capture."""
        body = {"transaction": {}}
        if amount_cents is not None:
            body["transaction"]["amount"] = amount_cents
        return self._request("POST", f"/transactions/{transaction_token}/capture.json", body)

    def void(self, transaction_token: str) -> dict:
        """Void a transaction before settlement."""
        return self._request("POST", f"/transactions/{transaction_token}/void.json")

    def credit(self, transaction_token: str, amount_cents: int | None = None) -> dict:
        """Refund after settlement. Omit amount for full refund."""
        body = {"transaction": {}}
        if amount_cents is not None:
            body["transaction"]["amount"] = amount_cents
        return self._request("POST", f"/transactions/{transaction_token}/credit.json", body)

    def refund(self, transaction_token: str, amount_cents: int | None = None, *,
               full: bool = True) -> dict:
        """A full refund tries void first (before settlement) and falls back to credit. A
        partial refund is always a credit of that amount: a void cancels the whole charge."""
        if full:
            try:
                return self.void(transaction_token)
            except SpreedlyError:
                pass
        return self.credit(transaction_token, amount_cents)

    def show_transaction(self, transaction_token: str) -> dict:
        """The transaction as the gateway holds it — how a webhook is confirmed."""
        return self._request("GET", f"/transactions/{transaction_token}.json")

    # ── Gateway management ───────────────────────────────────────────

    def add_gateway(self, gateway_type: str, credentials: dict) -> dict:
        """Add a cash gateway (Stripe, PayPal, etc.)."""
        body = {"gateway": {"gateway_type": gateway_type, **credentials}}
        return self._request("POST", "/gateways.json", body)

    def list_gateways(self) -> dict:
        """List all configured gateways."""
        return self._request("GET", "/gateways.json")

    # ── Cash method info ──────────────────────────────────────────

    def get_payment_method(self, pm_token: str) -> dict:
        """Retrieve Spreedly payment method details (never returns full card number)."""
        return self._request("GET", f"/payment_methods/{pm_token}.json")

    def retain_payment_method(self, pm_token: str) -> dict:
        """Retain (vault) a Spreedly payment method for future use."""
        return self._request("PUT", f"/payment_methods/{pm_token}/retain.json")

    def redact_payment_method(self, pm_token: str) -> dict:
        """Permanently remove a Spreedly payment method from the vault."""
        return self._request("PUT", f"/payment_methods/{pm_token}/redact.json")


class SpreedlyError(Exception):
    """The gateway answered, and refused."""

    def __init__(self, message: str, status_code: int = 0):
        super().__init__(message)
        self.status_code = status_code


class GatewayUnanswered(Exception):
    """It may have done what was asked. Not a SpreedlyError: a void with no answer is not followed by a credit."""


# Charging and refunding a Cash: services/cash/cash_commands.py (the pay and refund
# commands). This module is the gateway client only.
