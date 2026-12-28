"""Cash gateway integration via Spreedly.

Spreedly is a universal payment aggregator. One integration, 100+ gateways.
WC3 talks to Spreedly; Spreedly talks to the company's own gateway (Stripe, PayPal, Braintree, etc.).
The Spreedly Connection is the one doorway: its keys, whether it is in use, test mode, the currency and the
accounts money is taken into by hand (config.gateway) are on it.

TOKEN RULE (established 2026-08-05; Bill, 2026-12-27, Q768, Q774: "Last four + references", and Q778):
  WC3 stores ONLY: the card's last four digits, the gateway's references to the charge and its refunds, and the
  charge's authorization code when the gateway gives one (authorization_code, below).
  NEVER: card number, CVV, the card's own token (pm_xxx), its type, expiry or fingerprint, or anything replayable.
  The gateway's client-side SDK (iframe) collects card data.
  Our HTML/JS never touches card data. Token in a token.
  Nor is Spreedly asked to keep the card after a charge (Bill, 2026-12-27, Q776): no retain_on_success is sent,
  and Spreedly keeps a card for later charges only when asked.
"""

import hashlib
import hmac
import logging
import re
import requests
from decimal import Decimal
from django.utils import timezone

logger = logging.getLogger(__name__)


class SpreedlyService:
    """Universal cash gateway via Spreedly."""

    BASE = "https://core.spreedly.com/v1"

    def __init__(self, env_key: str, access_secret: str, gateway_token: str, test_mode: bool = True,
                 signing_key: str = '', currency: str = ''):
        self.env_key = env_key
        self.access_secret = access_secret
        self.gateway_token = gateway_token
        self.test_mode = test_mode          # as the Connection says: real only when it says so
        self.currency = currency            # the Connection's: what a card is charged in
        self.signing_key = signing_key      # what Spreedly signs its webhook with; needed for nothing else

    @classmethod
    def from_connection(cls):
        """Built with the keys of the one Spreedly Connection in use (card_connection). Raises NotSetUp, saying
        which of the three things is missing, and ConnectionUnavailable when the keys are another database's
        or cannot be opened."""
        conn = card_connection()
        # encryption.credentials: client_id = Spreedly environment key, client_secret =
        # access secret, token = gateway token, signing_key = the environment's signing secret
        # (apps/sync/models/connection_pydantic.py).
        from apps.sync.services.connections import credentials
        creds = credentials(conn)
        if not (creds.get('client_id') and creds.get('client_secret') and creds.get('token')):
            raise KeysMissing(f'Connection {conn.pk} ({conn.name}) does not hold all three keys')
        config = conn.config or {}
        settings = config.get('settings') or {}
        return cls(creds['client_id'], creds['client_secret'], creds['token'],
                   test_mode=bool(settings.get('test_mode', True)), signing_key=creds.get('signing_key') or '',
                   currency=config.get('currency') or '')

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        """Make authenticated request to Spreedly API: the one way in and out. The path can hold the gateway's
        token, and requests puts the path in the text of its errors; Spreedly's answer can quote the card's
        token. None of them is logged, raised or returned (_without_keys). A refund, a void or a look-up does not
        name the card it is about, so a token its answer names nowhere but in a sentence is known by its form
        (_without_a_token)."""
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
            msg = _without_a_token(msg, path)
            logger.error('Spreedly %s %s → %s: %s', method, self._without_keys(does, cards), resp.status_code, msg)
            txn = data.get('transaction')
            raise SpreedlyError(msg, status_code=resp.status_code,
                                state=str(txn.get('state') or '') if isinstance(txn, dict) else '')
        return _worded_without_a_token(self._without_keys(data, cards), path)

    def _without_keys(self, said, cards=()):
        """What the gateway said, text or a whole answer, with the company's keys and these cards' tokens
        taken out of every text in it."""
        if isinstance(said, dict):
            return {name: self._without_keys(value, cards) for name, value in said.items()}
        if isinstance(said, list):
            return [self._without_keys(value, cards) for value in said]
        if isinstance(said, str):
            for key in (self.gateway_token, self.access_secret, self.signing_key, *cards):
                said = said.replace(key, '[key removed]') if key else said
        return said

    # ── Transactions ─────────────────────────────────────────────────

    def purchase(self, payment_method_token: str, amount_cents: int, order_id: str = "") -> dict:
        """Authorize + capture in one step, in the Connection's currency (Bill, 2026-12-28, Q791)."""
        body = {
            "transaction": {
                "payment_method_token": payment_method_token,
                "amount": amount_cents,
                "currency_code": self.currency,
                "order_id": order_id,
            }
        }
        return self._request("POST", f"/gateways/{self.gateway_token}/purchase.json", body)

    def authorize(self, payment_method_token: str, amount_cents: int, order_id: str = "") -> dict:
        """Authorize only — capture later. In the Connection's currency."""
        body = {
            "transaction": {
                "payment_method_token": payment_method_token,
                "amount": amount_cents,
                "currency_code": self.currency,
                "order_id": order_id,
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
        partial refund is always a credit of that amount: a void cancels the whole charge.
        Only a void the gateway refused is followed by a credit: one whose outcome it does not
        say (408, 5xx, "result unknown") may have been done (L2b-047; Bill, 2026-12-28, Q789)."""
        if full:
            try:
                return self.void(transaction_token)
            except SpreedlyError as e:
                if not e.refused:
                    raise
        return self.credit(transaction_token, amount_cents)

    def show_transaction(self, transaction_token: str) -> dict:
        """The transaction as the gateway holds it — how a webhook is confirmed."""
        return self._request("GET", f"/transactions/{transaction_token}.json")

    def is_signed(self, txn: dict) -> bool:
        """Whether Spreedly signed this transaction of a webhook: the HMAC, keyed with the environment's signing
        secret, of the values its `signed.fields` names, in that order, joined by "|"
        (https://developer.spreedly.com/docs/signed-requests). The transaction's token must be among them. Raises
        SigningKeyMissing when the Connection holds no signing key: nothing can be checked, so nothing is taken."""
        if not self.signing_key:
            raise SigningKeyMissing('the Spreedly Connection in use holds no signing key')
        signed = txn.get('signed')
        if not isinstance(signed, dict) or signed.get('algorithm') not in SIGNED_WITH:
            return False
        named, signature = signed.get('fields'), signed.get('signature')
        if not isinstance(named, str) or len(named) > NAMES_LIMIT or not isinstance(signature, str) or len(signature) > 200:
            return False
        fields = named.split()
        # The sender chooses the names, and nothing is proved yet. Each names one plain value of this transaction,
        # once: so what is joined is never longer than what was sent (a name repeated 8,000 times made 140 MB of
        # a 56 KB body: review of fix/card-finish, 1).
        if 'token' not in fields or len(set(fields)) != len(fields) or not all(
                name in txn and not isinstance(txn[name], (dict, list)) for name in fields):
            return False
        try:
            said = '|'.join(_as_signed(txn[name]) for name in fields).encode()
            theirs = signature.encode()
        except UnicodeEncodeError:                       # half a character: Spreedly signed no such text
            return False
        ours = hmac.new(self.signing_key.encode(), said, getattr(hashlib, signed['algorithm'])).hexdigest()
        return hmac.compare_digest(ours.encode(), theirs)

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

    def redact_payment_method(self, pm_token: str) -> dict:
        """Permanently remove a Spreedly payment method from the vault."""
        return self._request("PUT", f"/payment_methods/{pm_token}/redact.json")


#: The form of Spreedly's tokens: one unbroken run of 20 or more letters and digits (27 in its guides). It holds a
#: letter and a digit, or, as about one in a hundred does, no digit but both small and capital letters. The second
#: net only: a token this call sent or was answered with is known by its value (_card_tokens).
_A_TOKEN = re.compile(r'(?<![A-Za-z0-9])(?:(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])|(?=[A-Z]*[a-z])(?=[a-z]*[A-Z]))'
                      r'[A-Za-z0-9]{20,}(?![A-Za-z0-9])')


def _without_a_token(text: str, path: str) -> str:
    """A sentence of the gateway's without anything that has a token's form, but for what the call itself named in its
    path: the transaction a person may need to look up."""
    named = set() if path.startswith('/payment_methods/') else set(re.split(r'[/.]', path))
    return _A_TOKEN.sub(lambda found: found[0] if found[0] in named else '[key removed]', text)


def _worded_without_a_token(node, path: str):
    """An answer with every sentence in it (its `message` leaves) so. Its own references are not sentences and stay."""
    if isinstance(node, dict):
        return {name: _without_a_token(value, path) if name == 'message' and isinstance(value, str)
                else _worded_without_a_token(value, path) for name, value in node.items()}
    return [_worded_without_a_token(value, path) for value in node] if isinstance(node, list) else node


#: How long the list of names in `signed.fields` may be. A transaction has about 30 fields.
NAMES_LIMIT = 2000
#: The digests a webhook may name. Spreedly's guide shows sha1.
SIGNED_WITH = ('sha1', 'sha256', 'sha512')


def _as_signed(value) -> str:
    """A value as Spreedly writes it in what it signs: nothing for null, true and false in small letters."""
    return '' if value is None else str(value).lower() if isinstance(value, bool) else str(value)


def _card_tokens(path: str, *bodies) -> set:
    """The payment method tokens a call names: in its path, in what was sent, and in what came back, an answer
    that refuses included."""
    found = {path.split('/')[2].removesuffix('.json')} if path.startswith('/payment_methods/') else set()

    def look(node):
        if isinstance(node, dict):
            method = node.get('payment_method')
            of_it = (method.get('token'), method.get('third_party_token')) if isinstance(method, dict) else ()
            found.update(t for t in (node.get('payment_method_token'), *of_it) if t and isinstance(t, str))
        for held in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
            look(held)
    look(list(bodies))
    return found


#: Where Spreedly documents a gateway's authorization code: under the transaction's
#: gateway_specific_response_fields.<gateway>, at this path. Read 2026-12-27 in each gateway's guide, listed at
#: https://developer.spreedly.com/docs/supported-gateways (Stripe's: /docs/stripe-gateway-guide).
_AUTH_CODE_AT = {gateway: path for path, gateways in {
    'auth_code': 'adyen adyen_checkout bambora_na barclaycard_smartpay beanstream bridge_pay card_connect connex_pay '
                 'ecrypt first_pay moneris moneris_rest optimal_payments orbital payment_express paysafe safe_charge '
                 'usa_epay',
    'authorization_code': 'airwallex authorize_net cyber_source cyber_source_rest forte mercado_pago niubiz paymentez '
                          'payu_latam stripe stripe_payment_intents tns wompi',
    'approval_code': 'commerce_hub elavon ipg kushki pay_trace',
    'authorisation_code': 'global_collect iveri',
    'card_authorization_code': 'decidir decidir_plus',
    'authcode': 'nmi realex',
    'processor_authorization_code': 'braintree',
    'ds_response_authorisation_code': 'redsys',
    'approval_number': 'payplus',
    'cod_autoriza': 'visanet_peru',
    'transaction_status.authcode': 'ebanx',
    'result_details.AuthCode': 'nomu_pay',
    'underlying_network_details.visa.auth_code': 'pay_dot_com',         # documented for Visa only
}.items() for gateway in gateways.split()}


def authorization_code(txn: dict) -> str:
    """The authorization (approval) code of a transaction Spreedly answered with, or '' when it gave none.

    Read only at the places Spreedly documents (_AUTH_CODE_AT); no other value stands in for it. A gateway that is
    not listed there gives none. Left out because their guides do not settle it: sage_pay (two codes, neither
    explained), snap_pay and nuvei (no example of where the field sits), and worldpay, vpos, plexo, cenpos, migs,
    jetpay and jetpay_v2 (a value the guide does not call an authorization code).

    Spreedly's normalized gateway_response.raw_payment_outcome_data.authorization_code is documented for its
    /transactions endpoint only, not yet for the /gateways purchase used here:
    https://developer.spreedly.com/docs/normalized-request-and-response-fields"""
    for gateway, held in (txn.get('gateway_specific_response_fields') or {}).items():
        if gateway in _AUTH_CODE_AT:
            for name in _AUTH_CODE_AT[gateway].split('.'):
                held = held.get(name) if isinstance(held, dict) else None
            if isinstance(held, str) and held.strip():
                return held.strip()
    return ''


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


class SigningKeyMissing(NotSetUp):
    """The one in use holds no signing key, so no webhook can be checked. Charging does not need it."""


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


def takes_events() -> bool:
    """config.webhook_on of the Connection in use: whether payment events are taken at all (Q792). Asked
    before anything of an event is read, so it opens no key. Raises NotSetUp when none is in use."""
    return (card_connection().config or {}).get('webhook_on') is True


#: The states in which Spreedly says a transaction was not done.
NOT_DONE = ('failed', 'gateway_processing_failed')
#: The HTTP answers that turn a request away: nothing was done. Not 408, which Spreedly gives when it could not
#: learn what the end gateway did, and not a 5xx.
TURNED_AWAY = (400, 401, 402, 403, 404, 422, 429)


class SpreedlyError(Exception):
    """The gateway answered, and refused."""


def outcome(txn: dict) -> str:
    """What a transaction says of itself: 'succeeded', 'failed', or 'unknown' for every other answer
    (pending, gateway_processing_result_unknown, no state at all). Unknown is never read as failed."""
    if txn.get('succeeded') is True:
        return 'succeeded'
    return 'failed' if txn.get('state') in NOT_DONE else 'unknown'


class SpreedlyError(Exception):
    """The gateway answered with an error. ``refused``: it says nothing was done; otherwise it may have been."""

    def __init__(self, message: str, status_code: int = 0, state: str = ''):
        super().__init__(message)
        self.status_code = status_code
        self.state = state                  # the transaction's own, when the answer carries one

    @property
    def refused(self) -> bool:
        return self.status_code in TURNED_AWAY and self.state in ('', *NOT_DONE)


class GatewayUnanswered(Exception):
    """It may have done what was asked. Not a SpreedlyError: a void with no answer is not followed by a credit."""


# Charging and refunding a Cash: services/cash/cash_commands.py (the pay and refund
# commands). This module is the gateway client only.
