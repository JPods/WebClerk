"""
USPS REST API carrier implementation.

USPS migrated to OAuth 2.0 REST APIs in 2024 (replacing Web Tools XML).
Endpoints: https://apis.usps.com/

Authentication: OAuth 2.0 client credentials.
  POST /oauth2/v3/token with client_id + client_secret

Connection encryption.credentials:
  client_id       — USPS developer app client ID
  client_secret   — USPS developer app client secret

Connection config.settings:
  price_type      — 'RETAIL' (default) or 'COMMERCIAL'
  test_mode       — True = sandbox (apis-tem.usps.com), False = production
"""
from __future__ import annotations

import time
from datetime import date
from typing import Any, Dict, List, Optional

from apps.core.services.door import Refused

from .base import (
    Address, AddressValidation, CarrierBase, Key, Package, Rate,
    Shipment, TrackingEvent, TrackingResult, register_carrier,
)

PRODUCTION_BASE = 'https://apis.usps.com'
SANDBOX_BASE = 'https://apis-tem.usps.com'

USPS_SERVICES = {
    'USPS_GROUND_ADVANTAGE': 'USPS Ground Advantage',
    'PRIORITY_MAIL': 'Priority Mail',
    'PRIORITY_MAIL_EXPRESS': 'Priority Mail Express',
    'MEDIA_MAIL': 'Media Mail',
    'PARCEL_SELECT': 'Parcel Select',
    'LIBRARY_MAIL': 'Library Mail',
}


@register_carrier
class USPSCarrier(CarrierBase):
    carrier_code = 'usps'
    carrier_name = 'USPS'
    needs_size = True
    keys = (Key('client_id', 'Consumer key'), Key('client_secret', 'Consumer secret'))

    def __init__(self, connection_config: Dict[str, Any]):
        super().__init__(connection_config)
        self._token: str = ''
        self._token_expires: float = 0
        self._test_mode = self.settings.get('test_mode', False)
        self._base = SANDBOX_BASE if self._test_mode else PRODUCTION_BASE

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires:
            return self._token

        data = self._send('POST', f'{self._base}/oauth2/v3/token',
            data={
                'grant_type': 'client_credentials',
                'client_id': self.credentials['client_id'],
                'client_secret': self.credentials['client_secret'],
            },
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
            timeout=15,
        )
        self._token = data['access_token']
        self._token_expires = time.time() + int(data.get('expires_in', 3600)) - 60
        return self._token

    def _headers(self) -> Dict[str, str]:
        return {
            'Authorization': f'Bearer {self._get_token()}',
            'Content-Type': 'application/json',
        }

    def get_rates(
        self,
        origin: Address,
        destination: Address,
        packages: List[Package],
        ship_date: Optional[date] = None,
    ) -> List[Rate]:
        url = f'{self._base}/shipments/v3/options/search'
        ship_dt = (ship_date or date.today()).isoformat()

        # USPS prices one piece at a time: a service's rate is its sum over the packages, and a
        # service that will not take every package is not offered.
        totals: Dict[str, Rate] = {}
        for i, pkg in enumerate(packages):
            payload = {
                'pricingOptions': [{'priceType': self.settings.get('price_type') or 'RETAIL'}],
                'originZIPCode': origin.zip_code[:5],
                'destinationZIPCode': destination.zip_code[:5],
                'packageDescription': {
                    'weight': round(pkg.weight_lbs, 4),
                    'length': pkg.length_in, 'width': pkg.width_in, 'height': pkg.height_in,
                    'mailClass': 'ALL', 'mailingDate': ship_dt,
                },
            }
            data = self._send('POST', url, json=payload, headers=self._headers(), timeout=30)
            cheapest = _usps_cheapest(data)
            if i == 0:
                totals = cheapest
                continue
            totals = {code: rate for code, rate in totals.items() if code in cheapest}
            for code, rate in totals.items():
                more = cheapest[code]
                rate.base_cost = rate.total_cost = round(rate.total_cost + more.total_cost, 2)
                rate.transit_days = max(rate.transit_days, more.transit_days)
                rate.delivery_date = max(rate.delivery_date or '', more.delivery_date or '')
                rate.raw = {'packages': [*rate.raw['packages'], *more.raw['packages']]}
        rates = [self.apply_surcharges(rate) for rate in totals.values()]

        rates.sort(key=lambda r: r.total_cost)
        return rates

    def create_shipment(
        self,
        origin: Address,
        destination: Address,
        packages: List[Package],
        service_code: str,
        ship_date: Optional[date] = None,
        reference: str = '',
    ) -> Shipment:
        raise self._no_labels()

    def cancel_shipment(self, tracking_number: str) -> bool:
        raise self._no_labels()

    def _no_labels(self) -> Refused:
        # A label is paid from a USPS payment account (CRID, MID, EPS) under a separate payment
        # token, and answers in parts. Not built: refused before anything is sent.
        return Refused(409, 'not_offered_by_carrier',
                       'USPS labels are not made here yet: they need a USPS payment account as well as '
                       'these keys. Buy or cancel the label with USPS and enter its tracking number.')

    def track(self, tracking_number: str) -> TrackingResult:
        url = f'{self._base}/tracking/v3/tracking/{tracking_number}'
        params = {'expand': 'DETAIL'}

        data = self._send('GET', url, params=params, headers=self._headers(), timeout=15)

        tracking = data.get('trackingNumber', tracking_number)
        summary = data.get('statusSummary', '')
        events = []
        for evt in data.get('trackingEvents', []):
            events.append(TrackingEvent(
                timestamp=evt.get('eventTimestamp', ''),
                status=evt.get('eventCode', ''),
                description=evt.get('eventType', ''),
                city=evt.get('eventCity', ''),
                state=evt.get('eventState', ''),
                zip_code=evt.get('eventZIP', ''),
                country=evt.get('eventCountry', 'US'),
            ))

        # The scan says Delivered; the summary may say 'could not be delivered'.
        delivered = any(e.description.lower().startswith('delivered') for e in events)
        return TrackingResult(
            carrier='usps',
            tracking_number=tracking,
            status=summary,
            delivered=delivered,
            events=events,
            raw=data,
        )

    def validate_address(self, address: Address) -> AddressValidation:
        url = f'{self._base}/addresses/v3/address'
        params = {
            'streetAddress': address.street1,
            'secondaryAddress': address.street2,
            'city': address.city,
            'state': address.state,
            'ZIPCode': address.zip_code,
        }

        data = self._send('GET', url, params=params, headers=self._headers(), timeout=10)

        addr = data.get('address', {})
        corrected = Address(
            street1=addr.get('streetAddress', address.street1),
            street2=addr.get('secondaryAddress', ''),
            city=addr.get('city', address.city),
            state=addr.get('state', address.state),
            zip_code=addr.get('ZIPCode', address.zip_code),
            country='US',
        )

        # DPV: Y, D and S are addresses USPS delivers to (D and S lack or miss the unit); N is not one.
        found = (data.get('additionalInfo') or {}).get('DPVConfirmation', '')
        return AddressValidation(valid=found in ('Y', 'D', 'S'), corrected=corrected,
                                 messages=['The apartment or suite is missing or not known.'] if found in ('D', 'S') else [])


def _usps_cheapest(data: Dict[str, Any]) -> Dict[str, Rate]:
    """The cheapest way to send one package by each mail class, fees included."""
    best: Dict[str, Rate] = {}
    options = [o for p in data.get('pricingOptions', []) for s in p.get('shippingOptions', [])
               for o in s.get('rateOptions', [])]
    for option in options:
        price, detail = option.get('totalBasePrice'), (option.get('rates') or [{}])[0]
        code = detail.get('mailClass', '')
        if price is None or not code or (code in best and best[code].total_cost <= float(price)):
            continue
        promise = option.get('commitment') or {}
        days = str(promise.get('name') or '').split(' ')[0]
        best[code] = Rate(carrier='usps', service_code=code, service_name=USPS_SERVICES.get(code, code),
                          base_cost=float(price), total_cost=float(price),
                          transit_days=int(days) if days.isdigit() else 0,
                          delivery_date=promise.get('expectedDeliveryDate', ''), raw={'packages': [option]})
    return best
