"""
DHL Express REST API carrier implementation.

Endpoints: https://express.api.dhl.com/mydhlapi/

Authentication: Basic Auth (user ID + password from DHL developer portal).

Connection encryption.credentials:
  user_id         — DHL Express API user ID
  password        — DHL Express API password
  account_number  — DHL Express account number

Connection config.settings:
  label_format    — 'pdf', 'zpl', 'epl' or 'lp2'
  test_mode       — True = sandbox (express.api.dhl.com/mydhlapi/test/), False = production
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from apps.core.services.door import Refused

from .base import (
    Address, CarrierBase, Key, Package, Rate,
    Shipment, TrackingEvent, TrackingResult, register_carrier,
)

PRODUCTION_BASE = 'https://express.api.dhl.com/mydhlapi'
SANDBOX_BASE = 'https://express.api.dhl.com/mydhlapi/test'

DHL_SERVICES = {
    'N': 'DHL Express Domestic',
    'P': 'DHL Express Worldwide',
    'U': 'DHL Express Worldwide (EU)',
    'K': 'DHL Express 9:00',
    'E': 'DHL Express 9:00 (Non-Doc)',
    'T': 'DHL Express 12:00',
    'Y': 'DHL Express 12:00 (Non-Doc)',
    'D': 'DHL Express Worldwide (Doc)',
}


@register_carrier
class DHLCarrier(CarrierBase):
    carrier_code = 'dhl'
    carrier_name = 'DHL Express'
    needs_size = True
    needs_city = True
    keys = (Key('user_id', 'API key'), Key('password', 'API secret'), Key('account_number', 'Account number'))

    def __init__(self, connection_config: Dict[str, Any]):
        super().__init__(connection_config)
        self._test_mode = self.settings.get('test_mode', False)
        self._base = SANDBOX_BASE if self._test_mode else PRODUCTION_BASE

    def _auth(self):
        return (self.credentials.get('user_id', ''), self.credentials.get('password', ''))

    def _headers(self) -> Dict[str, str]:
        return {'Content-Type': 'application/json'}

    def get_rates(
        self,
        origin: Address,
        destination: Address,
        packages: List[Package],
        ship_date: Optional[date] = None,
    ) -> List[Rate]:
        url = f'{self._base}/rates'
        payload = {
            'customerDetails': {
                name: {'postalCode': a.zip_code, 'cityName': a.city, 'countryCode': a.country or 'US'}
                for name, a in (('shipperDetails', origin), ('receiverDetails', destination))
            },
            'accounts': [{'typeCode': 'shipper', 'number': self.credentials.get('account_number', '')}],
            'plannedShippingDateAndTime': _dhl_when(ship_date),
            'unitOfMeasurement': 'metric',
            'isCustomsDeclarable': _crosses_border(origin, destination),
            'packages': [_dhl_package(p) for p in packages],
        }
        data = self._send('POST', url, json=payload, auth=self._auth(), headers=self._headers(), timeout=30)

        rates = []
        for product in data.get('products', []):
            code = product.get('productCode', '')
            # BILLC is the currency the account is billed in; the others can be 0.
            price_entry = next((p for p in product.get('totalPrice', []) if p.get('currencyType') == 'BILLC'), {})
            if not price_entry.get('price'):
                continue                    # a service with no price is not offered free

            rate = Rate(
                carrier='dhl',
                service_code=code,
                service_name=product.get('productName') or DHL_SERVICES.get(code, code),
                base_cost=float(price_entry.get('price', 0)),
                total_cost=float(price_entry.get('price', 0)),
                currency=price_entry.get('priceCurrency', 'USD'),
                transit_days=int(product.get('deliveryCapabilities', {}).get('totalTransitDays', 0) or 0),
                delivery_date=product.get('deliveryCapabilities', {}).get('estimatedDeliveryDateAndTime', ''),
                raw=product,
            )
            rate = self.apply_surcharges(rate)
            rates.append(rate)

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
        url = f'{self._base}/shipments'
        if _crosses_border(origin, destination):
            raise Refused(409, 'not_offered_by_carrier',
                          'A DHL label across a border needs a customs declaration, which is not made here yet. '
                          'Make this label with DHL and enter its tracking number.')
        label_fmt = self._label_format({'pdf': 'pdf', 'zpl': 'zpl', 'epl': 'epl', 'lp2': 'lp2'})

        pkg_list = []
        for pkg in packages:
            pkg_list.append({**_dhl_package(pkg),
                             'customerReferences': [{'value': reference[:35]}] if reference else []})

        payload = {
            'plannedShippingDateAndTime': _dhl_when(ship_date),
            'pickup': {'isRequested': False},
            'productCode': service_code,
            'accounts': [{'typeCode': 'shipper', 'number': self.credentials.get('account_number', '')}],
            'customerDetails': {
                'shipperDetails': _dhl_contact(origin),
                'receiverDetails': _dhl_contact(destination),
            },
            'content': {
                'packages': pkg_list,
                'isCustomsDeclarable': False,
                'description': 'Shipment',
                'unitOfMeasurement': 'metric',
            },
            'outputImageProperties': {
                'encodingFormat': label_fmt,
                'imageOptions': [{'typeCode': 'label', 'templateName': 'ECOM26_84_001'}],
            },
        }

        data = self._send('POST', url, json=payload, auth=self._auth(), headers=self._headers(), timeout=30)

        track_num = data.get('shipmentTrackingNumber', '')
        documents = [d for d in data.get('documents', []) if d.get('typeCode') == 'label']
        label_b64 = documents[0].get('content', '') if documents else ''

        import base64
        label_bytes = base64.b64decode(label_b64) if label_b64 else b''

        return Shipment(
            carrier='dhl',
            tracking_number=track_num,
            service_code=service_code,
            service_name=DHL_SERVICES.get(service_code, service_code),
            total_cost=next((float(c.get('price') or 0) for c in data.get('shipmentCharges', [])
                             if c.get('currencyType') == 'BILLC'), 0.0),
            label_format=label_fmt,
            label_data=label_bytes,
            ship_date=(ship_date or date.today()).isoformat(),
            raw=data,
        )

    def track(self, tracking_number: str) -> TrackingResult:
        url = f'{self._base}/shipments/{tracking_number}/tracking'

        data = self._send('GET', url, auth=self._auth(), headers=self._headers(), timeout=15)

        shipments = data.get('shipments', [{}])
        shipment = shipments[0] if shipments else {}
        # shipment.status is how the request went, not where the parcel is: the last event says that.
        scans = sorted(shipment.get('events', []), key=lambda e: (e.get('date', ''), e.get('time', '')))
        events = [TrackingEvent(timestamp=f"{e.get('date', '')}T{e.get('time', '')}", status=e.get('typeCode', ''),
                                description=e.get('description', ''),
                                location=((e.get('serviceArea') or [{}])[0]).get('description', ''))
                  for e in scans]
        delivered = next((e for e in events if e.status == 'OK'), None)
        return TrackingResult(carrier='dhl', tracking_number=tracking_number,
                              status=events[-1].description if events else '', delivered=delivered is not None,
                              delivery_date=delivered.timestamp if delivered else '', events=events, raw=data)


def _crosses_border(origin: Address, destination: Address) -> bool:
    return (origin.country or 'US').upper() != (destination.country or 'US').upper()


def _dhl_when(ship_date: Optional[date]) -> str:
    return (ship_date or date.today()).strftime('%Y-%m-%dT17:00:00 GMT+00:00')


def _dhl_package(pkg: Package) -> Dict[str, Any]:
    """Kilograms and centimetres."""
    return {'weight': round(pkg.weight_lbs * 0.45359237, 3),
            'dimensions': {'length': round(pkg.length_in * 2.54, 1), 'width': round(pkg.width_in * 2.54, 1),
                           'height': round(pkg.height_in * 2.54, 1)}}


def _dhl_contact(addr: Address) -> Dict[str, Any]:
    return {
        'postalAddress': {
            'postalCode': addr.zip_code,
            'cityName': addr.city,
            'countryCode': addr.country or 'US',
            'provinceCode': addr.state,
            'addressLine1': addr.street1,
            'addressLine2': addr.street2,
        },
        'contactInformation': {
            'phone': addr.phone or '0000000000',
            'companyName': addr.company or addr.name,
            'fullName': addr.name,
            'email': addr.email,
        },
    }
