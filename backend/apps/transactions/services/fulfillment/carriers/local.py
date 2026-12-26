"""Local delivery: the company's own vehicle. No outside service and no keys.

The price is the one the company set on the Connection, config.local_delivery:
  base_charge     what a delivery costs; 0 is free, None is not set yet
  charge_per_lb   added for each pound
  zip_codes       where the company delivers; empty means anywhere
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import List, Optional

from apps.core.services.door import Refused
from common.decimals import money

from .base import Address, CarrierBase, Package, Rate, Shipment, TrackingResult, register_carrier


@register_carrier
class LocalCarrier(CarrierBase):
    carrier_code = 'local'
    carrier_name = 'Local delivery'

    def get_rates(self, origin: Address, destination: Address, packages: List[Package],
                  ship_date: Optional[date] = None) -> List[Rate]:
        ours = self.config.get('local_delivery') or {}
        if ours.get('base_charge') is None:
            raise Refused(409, 'local_rate_not_set',
                          f'{self.connection_name} has no price yet. Set local_delivery.base_charge on the '
                          f'Connection (0 for free delivery).')
        zips = {str(z).strip()[:5] for z in ours.get('zip_codes') or [] if str(z).strip()}
        if zips and (destination.zip_code or '').strip()[:5] not in zips:
            return []                       # outside the area: local delivery is not offered
        pounds = sum((Decimal(str(p.weight_lbs)) for p in packages), Decimal(0))
        cost = float(money(Decimal(str(ours['base_charge']))
                           + pounds * Decimal(str(ours.get('charge_per_lb') or 0))))
        return [self.apply_surcharges(Rate(carrier='local', service_code='local_delivery',
                                           service_name='Local delivery', base_cost=cost, total_cost=cost))]

    def create_shipment(self, origin, destination, packages, service_code, ship_date=None,
                        reference='') -> Shipment:
        raise self._by_hand('makes no label')

    def track(self, tracking_number: str) -> TrackingResult:
        raise self._by_hand('has no tracking number')

    def validate_address(self, address: Address):
        raise self._by_hand('does not check addresses')

    def cancel_shipment(self, tracking_number: str) -> bool:
        raise self._by_hand('has nothing to cancel with an outside carrier')

    def _by_hand(self, why: str) -> Refused:
        return Refused(409, 'not_offered_by_carrier', f'{self.connection_name} is your own delivery: it {why}.')
