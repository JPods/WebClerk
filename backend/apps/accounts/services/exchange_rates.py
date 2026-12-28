"""Exchange rates: the company profile's config.exchange_rates, the one place they are kept.

    {"base_currency": "USD", "precision_convert": 4, "precision_display": 2, "source": "manual",
     "dt_updated": <ms>, "rates": {"EUR": {"rate": 0.92, "dt_updated": <ms>, "source": "manual"}}}

A rate is base to foreign: 1 USD is 0.92 EUR. Every stored amount is base currency. The rate of the day is
stamped on a document when it is made (transactions/services/party_fill.take_exchange_rate); when its payment is journalized, the difference to today's
rate posts to the fx_gain_loss account (journalize._exchange_difference).
"""
from __future__ import annotations

import time
from decimal import Decimal
from typing import Optional

from django.apps import apps


class NoRate(ValueError):
    """There is no rate to work with; the message says what to enter, and where."""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _profile():
    profile = apps.get_model('core', 'Setting').objects.filter(purpose='wc:company_profile', is_active=True).first()
    if profile is None:
        raise NoRate('There is no company profile, so there are no exchange rates.')
    return profile


def _rates(profile) -> dict:
    held = (profile.config or {}).get('exchange_rates')
    if not isinstance(held, dict) or not held.get('base_currency'):
        raise NoRate('The company profile names no base currency (config.exchange_rates.base_currency).')
    return held


def base_currency() -> str:
    """The currency every stored amount is in."""
    return _rates(_profile())['base_currency'].upper()


def get_rate(currency_code: str) -> Optional[Decimal]:
    """Today's rate, base to foreign: 1 for the base currency, None when none is entered."""
    held, code = _rates(_profile()), currency_code.upper()
    if code == held['base_currency'].upper():
        return Decimal('1')
    rate = ((held.get('rates') or {}).get(code) or {}).get('rate')
    return Decimal(str(rate)) if rate else None


def set_rate(currency_code: str, rate: float, source: str = 'manual') -> None:
    """Enter today's rate in the company profile."""
    if not rate or rate <= 0:
        raise NoRate(f'{rate} is not a rate for {currency_code}: it must be above zero.')
    profile = _profile()
    held, now = _rates(profile), _now_ms()
    rates = {**(held.get('rates') or {}), currency_code.upper(): {'rate': rate, 'dt_updated': now, 'source': source}}
    profile.config = {**profile.config, 'exchange_rates': {**held, 'rates': rates, 'dt_updated': now, 'source': source}}
    profile.save()


def stamp(currency_code: str) -> dict:
    """What a document in this currency carries: today's rate, and when it was taken. {} for the base
    currency. Raises NoRate, which says where to enter one, when there is none."""
    code, rate = currency_code.upper(), get_rate(currency_code)
    if rate is None:
        raise NoRate(f'No exchange rate for {code}. Enter it in the company profile (config.exchange_rates.rates).')
    return {} if rate == 1 and code == _rates(_profile())['base_currency'].upper() else {
        'exchange_rate': float(rate), 'exchange_currency': code, 'dt_exchange': _now_ms()}
