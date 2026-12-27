"""
Carrier abstraction — one interface, every carrier.

Each carrier is a Connection record; config.carrier_code selects the class.
The company enters its own keys (Workflow > Carrier keys, carriers/keys.py),
kept in encryption.credentials, and sets the Connection active.

No local rate tables. If the API is down, rates are unavailable.
Stale data is worse than no data.

Carrier implementations:
  carriers/ups.py    — UPS REST OAuth 2.0
  carriers/fedex.py  — FedEx REST
  carriers/usps.py   — USPS Ground Advantage
  carriers/dhl.py    — DHL Express
  carriers/local.py  — the company's own delivery; no keys

WC2 heritage:
  - Fuel surcharge, handling, insurance as carrier-level config
  - Hundred-weight threshold (>150 lbs)
  - Business-day back-calculation for ship-on-date
  - ASN email pattern
  All live in the Connection config, not in code.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from apps.core.services.door import Refused

logger = logging.getLogger(__name__)

#: No label is bought or cancelled until a shipping screen asks for it and keeps it on the document: one
#: bought now would be saved nowhere, and asked for again. The one place to open it (Q728).
LABELS_OFFERED = False

#: An answer is read to this size and for this long, and no further.
ANSWER_BYTES = 10_000_000
ANSWER_SECONDS = 60

#: Refusals after which nobody here knows what the carrier did.
NO_CLEAR_ANSWER = ('carrier_unreachable', 'carrier_unclear')


# ---------------------------------------------------------------------------
# Data classes — carrier-agnostic
# ---------------------------------------------------------------------------

@dataclass
class Address:
    name: str = ''
    company: str = ''
    street1: str = ''
    street2: str = ''
    city: str = ''
    state: str = ''
    zip_code: str = ''
    country: str = 'US'
    phone: str = ''
    email: str = ''
    is_residential: bool = False


@dataclass
class Package:
    weight_lbs: float = 0.0
    length_in: float = 0.0
    width_in: float = 0.0
    height_in: float = 0.0
    declared_value: float = 0.0
    is_hazmat: bool = False
    description: str = ''


@dataclass
class Rate:
    """One rate option returned by get_rates()."""
    carrier: str = ''            # 'ups', 'fedex', 'usps', 'dhl'
    service_code: str = ''       # carrier-specific service code
    service_name: str = ''       # human-readable: "UPS Ground", "FedEx 2Day"
    total_cost: float = 0.0      # all-in cost to customer
    base_cost: float = 0.0       # before surcharges
    fuel_surcharge: float = 0.0
    handling: float = 0.0
    insurance: float = 0.0
    currency: str = 'USD'
    transit_days: int = 0
    delivery_date: Optional[str] = None  # ISO date
    guaranteed: bool = False
    raw: Dict[str, Any] = field(default_factory=dict)  # full API response


@dataclass
class Shipment:
    """Result of create_shipment()."""
    carrier: str = ''
    tracking_number: str = ''
    service_code: str = ''
    service_name: str = ''
    total_cost: Optional[float] = None    # None: the carrier did not say
    label_format: str = ''       # 'pdf', 'gif', 'zpl', 'png'
    label_data: bytes = b''      # raw label content
    label_url: str = ''          # if carrier returns a URL instead
    ship_date: str = ''          # ISO date
    delivery_date: str = ''
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TrackingEvent:
    timestamp: str = ''          # ISO datetime UTC
    status: str = ''             # 'in-transit', 'delivered', 'exception', etc.
    description: str = ''
    location: str = ''
    city: str = ''
    state: str = ''
    zip_code: str = ''
    country: str = ''


@dataclass
class TrackingResult:
    carrier: str = ''
    tracking_number: str = ''
    status: str = ''             # current status
    delivered: bool = False
    delivery_date: str = ''
    events: List[TrackingEvent] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AddressValidation:
    valid: bool = False
    corrected: Optional[Address] = None
    messages: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Base class — every carrier implements this
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Key:
    """One key a carrier gives a company, as ConnectionCredentials names it."""
    name: str
    label: str
    needed: bool = True


class CarrierBase(ABC):
    """Abstract carrier interface.

    Subclasses implement the wire protocol for each carrier's REST API.
    The Connection record's config provides credentials and carrier-specific
    settings (account number, meter number, markup percentage, etc.).
    """

    carrier_code: str = ''       # 'ups', 'fedex', 'usps', 'dhl'
    carrier_name: str = ''       # 'UPS', 'FedEx', 'USPS', 'DHL Express'
    keys: Tuple[Key, ...] = ()   # what the company must enter
    needs_size = False           # prices by size: each package needs length, width and height
    needs_city = False

    def __init__(self, connection_config: Dict[str, Any]):
        """Initialize with the Connection record's config dict."""
        self.config = connection_config
        self.credentials: Dict[str, Any] = {}    # set by get_carrier from Connection.encryption
        self.settings = connection_config.get('settings') or {}
        self.connection_name = self.carrier_name    # set by get_carrier: how a message names it
        self.test_mode = bool(self.settings.get('test_mode', True))   # as CarrierSettings: real only when it says so
        self._token = ''
        self._token_expires = 0.0
        self._buying = False         # a request that costs money has left

    # -- The one way out -----------------------------------------------------

    def _send(self, method: str, url: str, buys: bool = False, **kw) -> Dict[str, Any]:
        """Ask the carrier and return its JSON. Any failure is said, never passed over: a rate that
        did not come is not a rate of zero, and an address not checked is not a valid one."""
        kw.setdefault('timeout', 30)
        self._buying = self._buying or buys
        try:
            resp = self._ask(method, url, **kw)
        except httpx.HTTPError as e:
            logger.warning('%s did not answer: %s', self.carrier_name, type(e).__name__)
            raise Refused(502, 'carrier_unreachable',
                          f'{self.carrier_name} did not answer. Nothing was assumed; try again.')
        if resp.status_code in (401, 403):
            raise Refused(502, 'carrier_refused_keys',
                          f'{self.carrier_name} refused the keys on {self.connection_name}. Check them '
                          f'(Workflow > Carrier keys), and that test_mode matches the kind of key.')
        if resp.is_error:
            # A 5xx, or a 408, is a gateway's word: what stood behind it may have done the work.
            clear = resp.status_code < 500 and resp.status_code != 408
            raise Refused(502, 'carrier_error' if clear else 'carrier_unclear',
                          f'{self.carrier_name} answered {resp.status_code}: {self._without_keys(resp.text)[:300]}')
        try:
            answer = resp.json()
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise Refused(502, 'carrier_unclear', f'{self.carrier_name} sent an answer that cannot be read.')
        return answer

    def _ask(self, method: str, url: str, **kw) -> httpx.Response:
        until, held = time.monotonic() + ANSWER_SECONDS, bytearray()
        with httpx.stream(method, url, **kw) as resp:
            for part in resp.iter_bytes():
                held += part
                if len(held) > ANSWER_BYTES or time.monotonic() > until:
                    raise Refused(502, 'carrier_unclear', f'{self.carrier_name} sent an answer that is too large or too slow.')
            return httpx.Response(resp.status_code, content=bytes(held))

    def _bearer(self, url: str, lasts: int, **kw) -> str:
        """The carrier's OAuth token for these keys, asked for again when it runs out."""
        if not self._token or time.time() >= self._token_expires:
            data = self._send('POST', url, timeout=15,
                              headers={'Content-Type': 'application/x-www-form-urlencoded'}, **kw)
            if not data.get('access_token'):
                raise Refused(502, 'carrier_error', f'{self.carrier_name} took the keys and gave no token.')
            self._token = data['access_token']
            self._token_expires = time.time() + int(data.get('expires_in') or lasts) - 60
        return self._token

    @staticmethod
    def _number(tracking_number: Any) -> str:
        """A tracking number as it stands in a carrier's address: letters and digits, nothing else."""
        number = re.sub(r'[\s-]', '', str(tracking_number or ''))
        if not re.fullmatch(r'[A-Za-z0-9]{1,40}', number):
            raise Refused(400, 'tracking_number_invalid', 'A tracking number is letters and digits, 40 at most.')
        return number

    def _without_keys(self, text: str) -> str:
        """The text without this carrier's keys, the live token, or the two keys as a Basic header has them."""
        held = self.credentials
        secret = {str(v) for v in (*held.values(), self._token) if v}
        secret |= {base64.b64encode(f'{held[who]}:{held[key]}'.encode()).decode()
                   for who in ('user_id', 'client_id') for key in ('password', 'client_secret')
                   if held.get(who) and held.get(key)}
        written = {form for v in secret for form in (v, quote(v, safe=''), json.dumps(v)[1:-1])}
        for form in sorted(written, key=len, reverse=True):
            text = text.replace(form, '[key]')
        return text

    @staticmethod
    def _cost(said: Any) -> Optional[float]:
        """What a label cost; None when the carrier's figure is missing or no number."""
        try:
            cost = float(said)
        except (TypeError, ValueError):
            return None
        return cost if math.isfinite(cost) else None

    @staticmethod
    def _label(said: Any) -> bytes:
        """The label's bytes; empty when it is missing or damaged, which ship() reports with its number."""
        try:
            return base64.b64decode(re.sub(r'\s', '', said or ''), validate=True)
        except (TypeError, binascii.Error, ValueError):
            return b''

    # -- What a price needs --------------------------------------------------

    def rates(self, origin: Address, destination: Address, packages: List[Package],
              ship_date: Optional[date] = None) -> List[Rate]:
        """get_rates, once the shipment says enough to be priced. A missing weight or size is
        asked for, never made up: a rate for the wrong box is an estimate."""
        self._ask_for(self._lacks(origin, destination, packages), 'give a rate')
        return self.get_rates(origin, destination, packages, ship_date)

    def ship(self, origin: Address, destination: Address, packages: List[Package], service_code: str,
             ship_date: Optional[date] = None, reference: str = '') -> Shipment:
        """create_shipment, once the shipment says enough for a label. A label costs money, so an
        answer that did not come, or came without one, says that it may have been charged."""
        lacks = self._lacks(origin, destination, packages)
        for name, address in (('from', origin), ('to', destination)):
            if not (address.street1 or '').strip():
                lacks.append(f'the street it ships {name}')
        if not service_code:
            lacks.append('the service to ship by')
        self._ask_for(lacks, 'make a label')
        if len(packages) > 1:
            # The answer read here holds the first package's label; the others would be paid for and lost.
            raise Refused(409, 'one_package_a_label',
                          f'{self.carrier_name} labels are made here one package at a time. Ask for each package by itself.')
        look = f'It may have been charged: look for it with {self.carrier_name} before you ask again.'
        self._buying = False
        try:
            made = self.create_shipment(origin, destination, packages, service_code, ship_date, reference)
        except Refused as refused:
            if not self._buying or refused.code not in NO_CLEAR_ANSWER:
                raise                       # nothing was asked for yet, or the carrier said no
            said = refused.message if refused.code == 'carrier_unclear' else f'{self.carrier_name} did not answer.'
            raise Refused(502, refused.code, f'{said} {look}')
        except (ValueError, TypeError, LookupError, AttributeError) as e:
            if not self._buying:
                raise
            logger.error('%s: the answer about a label could not be read: %s', self.carrier_name, type(e).__name__)
            raise Refused(502, 'label_incomplete', f'{self.carrier_name} sent an answer that cannot be read. {look}')
        if not made.tracking_number or not (made.label_data or made.label_url):
            number = f'tracking number {made.tracking_number}' if made.tracking_number else 'no tracking number'
            raise Refused(502, 'label_incomplete',
                          f'{self.carrier_name} answered with {number} and '
                          f"{'a' if made.label_data or made.label_url else 'no usable'} label. {look}")
        return made

    def _lacks(self, origin: Address, destination: Address, packages: List[Package]) -> List[str]:
        lacks = []
        for name, address in (('from', origin), ('to', destination)):
            if not (address.zip_code or '').strip():
                lacks.append(f'the zip code it ships {name}')
            if self.needs_city and not (address.city or '').strip():
                lacks.append(f'the city it ships {name}')
        if not packages:
            lacks.append('at least one package')
        if any(not p.weight_lbs or p.weight_lbs <= 0 for p in packages):
            lacks.append('the weight of every package')
        if self.needs_size and any(not (p.length_in and p.width_in and p.height_in) for p in packages):
            lacks.append('the length, width and height of every package')
        return lacks

    def _ask_for(self, lacks: List[str], to_do: str) -> None:
        if lacks:
            raise Refused(400, 'shipment_incomplete', f"{self.carrier_name} needs {'; '.join(lacks)} to {to_do}.")

    def _label_format(self, offered: Dict[str, str]) -> str:
        """The carrier's word for settings.label_format; refused when it makes no such label."""
        wanted = str(self.settings.get('label_format') or '').lower()
        if wanted not in offered:
            raise Refused(409, 'label_format_not_offered',
                          f"{self.carrier_name} makes these labels: {', '.join(offered)}. Set settings.label_format "
                          f"on {self.connection_name} to one of them.")
        return offered[wanted]

    # -- Surcharges (from WC2 carrier-level fields, now in config) ----------

    def apply_surcharges(self, rate: Rate) -> Rate:
        """Apply carrier-level surcharges from Connection config.

        WC2 heritage: fuel_factor, handling_charge, insurance logic.
        These are additive on top of what the API returns.
        """
        s = self.settings

        # Fuel surcharge (percentage of base — some carriers include this,
        # some don't; config.apply_fuel controls whether we add it)
        if s.get('apply_fuel') and s.get('fuel_factor'):
            fuel = rate.base_cost * float(s['fuel_factor'])
            rate.fuel_surcharge += fuel
            rate.total_cost += fuel

        # Handling charge (flat per package)
        handling = float(s.get('handling_charge', 0))
        if handling:
            rate.handling += handling
            rate.total_cost += handling

        # Markup percentage (WC2: FedEx had 10% markup then round to dollar)
        markup_pct = float(s.get('markup_percent', 0))
        if markup_pct:
            markup = rate.total_cost * (markup_pct / 100)
            rate.total_cost += markup

        return rate

    # -- Abstract methods — each carrier implements --------------------------

    @abstractmethod
    def get_rates(
        self,
        origin: Address,
        destination: Address,
        packages: List[Package],
        ship_date: Optional[date] = None,
    ) -> List[Rate]:
        """Get available rates for a shipment.

        Returns multiple Rate objects — one per service level
        (Ground, 2Day, Next Day, etc.). Sorted by cost ascending.
        """
        ...

    @abstractmethod
    def create_shipment(
        self,
        origin: Address,
        destination: Address,
        packages: List[Package],
        service_code: str,
        ship_date: Optional[date] = None,
        reference: str = '',
    ) -> Shipment:
        """Create a shipment and get a label.

        Returns a Shipment with tracking number and label data.
        Label comes back as PDF, GIF, ZPL, or PNG depending on
        config.label_format preference.
        """
        ...

    @abstractmethod
    def track(self, tracking_number: str) -> TrackingResult:
        """Get tracking status and event history."""
        ...

    def validate_address(self, address: Address) -> AddressValidation:
        """Validate and optionally correct an address.

        Carriers that check addresses override this. One that does not says so: an
        address nobody checked is not a valid one.
        """
        raise Refused(409, 'not_offered_by_carrier', f'{self.carrier_name} does not check addresses here.')

    def cancel_shipment(self, tracking_number: str) -> bool:
        """Cancel/void a shipment. Returns True if successful.

        Not all carriers offer this.
        """
        raise Refused(409, 'not_offered_by_carrier',
                      f'{self.carrier_name} does not cancel shipments here. Cancel it with the carrier.')


# ---------------------------------------------------------------------------
# Registry — carrier_code → class
# ---------------------------------------------------------------------------

_CARRIER_REGISTRY: Dict[str, type] = {}


def register_carrier(cls: type) -> type:
    """Decorator to register a carrier implementation."""
    code = getattr(cls, 'carrier_code', '')
    if code:
        _CARRIER_REGISTRY[code] = cls
    return cls


def carrier_class(connection) -> type:
    """The class config.carrier_code names."""
    code = (connection.config or {}).get('carrier_code', '')
    cls = _CARRIER_REGISTRY.get(code)
    if not cls:
        raise Refused(409, 'unknown_carrier', f"{connection.name} names carrier {code!r}. "
                                              f"Carriers: {', '.join(sorted(_CARRIER_REGISTRY))}.")
    return cls


def get_carrier(connection) -> CarrierBase:
    """The carrier a Connection is for, holding that Connection's keys (encryption.credentials,
    which never leaves the server). Refused, saying what to do, until it is active and has them."""
    from apps.sync.services.connections import ConnectionNotOwned, credentials
    cls = carrier_class(connection)
    try:
        held = credentials(connection)
    except ConnectionNotOwned as e:
        raise Refused(409, 'connection_not_owned', str(e))
    missing = [k.label for k in cls.keys if k.needed and not held.get(k.name)]
    if missing:
        raise Refused(409, 'carrier_keys_missing',
                      f"{connection.name} needs your own keys: {', '.join(missing)}. Open the Connection "
                      f"and choose Workflow > Carrier keys.")
    if connection.status != 'active' or not connection.is_active:
        raise Refused(409, 'carrier_not_active',
                      f'{connection.name} is not in use. Set its status to active and save.')
    carrier = cls(connection.config or {})
    carrier.credentials = held
    carrier.connection_name = connection.name
    return carrier


def available_carriers() -> List[str]:
    """Return list of registered carrier codes."""
    return list(_CARRIER_REGISTRY.keys())
