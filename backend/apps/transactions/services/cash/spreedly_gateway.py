"""Cash gateway integration via Spreedly.

Spreedly is a universal payment aggregator. One integration, 100+ gateways.
WC3 talks to Spreedly; Spreedly talks to the company's own gateway (Stripe, PayPal, Braintree, etc.).
The Spreedly Connection is the one doorway: its keys, whether it is in use, and test mode are on it.

TOKEN RULE (established 2026-08-05; Bill, 2026-12-27, Q768 and Q774: "Last four + references"):
  WC3 stores ONLY: the card's last four digits, and the gateway's references to the charge and its refunds.
  NEVER: card number, CVV, the card's own token (pm_xxx), its type, expiry or fingerprint, or anything replayable.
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

    def __init__(self, env_key: str, access_secret: str, gateway_token: str, test_mode: bool = True):
        self.env_key = env_key
        self.access_secret = access_secret
        self.gateway_token = gateway_token
        self.test_mode = test_mode          # as the Connection says: real only when it says so

    @classmethod
    def from_connection(cls):
        """Built with the keys of the one Spreedly Connection in use (card_connection). Raises NotSetUp, saying
        which of the three things is missing, and ConnectionUnavailable when the keys are another database's
        or cannot be opened."""
        conn = card_connection()
        # encryption.credentials: client_id = Spreedly environment key, client_secret =
        # access secret, token = gateway token (apps/sync/models/connection_pydantic.py).
        from apps.sync.services.connections import credentials
        creds = credentials(conn)
        if not (creds.get('client_id') and creds.get('client_secret') and creds.get('token')):
            raise KeysMissing(f'Connection {conn.pk} ({conn.name}) does not hold all three keys')
        settings = (conn.config or {}).get('settings') or {}
        return cls(creds['client_id'], creds['client_secret'], creds['token'],
                   test_mode=bool(settings.get('test_mode', True)))

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        """Make authenticated request to Spreedly API: the one way in and out. The path can hold the gateway's
        token, and requests puts the path in the text of its errors; Spreedly's answer can quote the card's
        token. None of them is logged, raised or returned (_without_keys)."""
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
            does = self._without_keys(does, _card_tokens(path, body))
            logger.error('Spreedly %s %s: no answer that could be read (%s)', method, does, type(e).__name__)
            raise GatewayUnanswered(f'The gateway gave no answer that could be read ({type(e).__name__}).') from None
        cards = _card_tokens(path, body, data)
        if resp.status_code >= 400:
            errors = data.get('errors', [])
            msg = self._without_keys(errors[0].get('message', resp.text) if errors else resp.text, cards)
            logger.error('Spreedly %s %s → %s: %s', method, self._without_keys(does, cards), resp.status_code, msg)
            raise SpreedlyError(msg, status_code=resp.status_code)
        return self._without_keys(data, cards)

    def _without_keys(self, said, cards=()):
        """What the gateway said, text or a whole answer, with the company's two keys and these cards' tokens
        taken out of every text in it."""
        if isinstance(said, dict):
            return {name: self._without_keys(value, cards) for name, value in said.items()}
        if isinstance(said, list):
            return [self._without_keys(value, cards) for value in said]
        if isinstance(said, str):
            for key in (self.gateway_token, self.access_secret, *cards):
                said = said.replace(key, '[key removed]') if key else said
        return said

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


def _card_tokens(path: str, *bodies) -> set:
    """The payment method tokens a call names: in its path, in what was sent, and in what came back."""
    found = {path.split('/')[2].removesuffix('.json')} if path.startswith('/payment_methods/') else set()

    def look(node):
        if isinstance(node, dict):
            method = node.get('payment_method')
            found.update(t for t in (node.get('payment_method_token'),
                                     method.get('token') if isinstance(method, dict) else None)
                         if t and isinstance(t, str))
        for held in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
            look(held)
    look(list(bodies))
    return found


#: config.provider of the Connection that is the doorway to Spreedly (seed_connections: conn-pay-spreedly).
PROVIDER = 'spreedly'


class NotSetUp(Exception):
    """Card payments cannot be taken, and nothing was sent. The text names no key."""


class NoneInUse(NotSetUp):
    """No Spreedly Connection is active."""


class SeveralInUse(NotSetUp):
    """More than one Spreedly Connection is active."""


class KeysMissing(NotSetUp):
    """The one in use does not hold all three keys."""


def card_connection():
    """The one Connection whose config.provider is 'spreedly' and that is in use (status active). A draft, a
    paused or a switched-off one charges nothing. None, or more than one, is refused: never a guess."""
    from apps.sync.models.connection import Connection
    rows = list(Connection.objects.filter(config__provider=PROVIDER, status='active', is_active=True)
                .order_by('pk')[:2])
    if not rows:
        raise NoneInUse('no Spreedly Connection is active')
    if len(rows) > 1:
        raise SeveralInUse('more than one Spreedly Connection is active')
    return rows[0]


class SpreedlyError(Exception):
    """The gateway answered, and refused."""

    def __init__(self, message: str, status_code: int = 0):
        super().__init__(message)
        self.status_code = status_code


class GatewayUnanswered(Exception):
    """It may have done what was asked. Not a SpreedlyError: a void with no answer is not followed by a credit."""


# Charging and refunding a Cash: services/cash/cash_commands.py (the pay and refund
# commands). This module is the gateway client only.
