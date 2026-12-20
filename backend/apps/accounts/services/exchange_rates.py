"""Exchange Rate Service — Setting-based currency conversion.

All transactions operate in base currency (like all datetimes are UTC).
Exchange rates live in a single Setting record (purpose='wc:exchange_rates').
When printing or sharing with a trading partner, the rate captured at
transaction time is applied. When the payment is journalized, the difference
between the captured rate and the current rate posts in its own entry, cash
against the fx_gain_loss account (journalize._exchange_difference).

Setting config structure:
    {
        "base_currency": "USD",
        "precision_convert": 4,
        "precision_display": 2,
        "rates": {
            "EUR": {"rate": 0.92, "dt_updated": 1723334400000},
            "GBP": {"rate": 0.79, "dt_updated": 1723334400000},
            "CAD": {"rate": 1.36, "dt_updated": 1723334400000}
        },
        "dt_updated": 1723334400000,
        "source": "manual"
    }

Usage:
    from apps.accounts.services.exchange_rates import (
        get_rate, convert, capture_rate,
    )

    rate = get_rate('EUR')                     # current rate
    foreign = convert(100.00, 'EUR')           # USD → EUR
    base = convert(92.00, 'EUR', to_base=True) # EUR → USD
    capture_rate('EUR', invoice)               # stamp rate on transaction
"""
from __future__ import annotations

import logging
import time
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from django.apps import apps

logger = logging.getLogger(__name__)

_SETTING_PURPOSE = 'wc:exchange_rates'
_SETTING_PARENT = 'setting'


def _now_ms() -> int:
    return int(time.time() * 1000)


def _get_config() -> dict:
    """Load the exchange rates Setting config."""
    Setting = apps.get_model('core', 'Setting')
    setting = Setting.objects.filter(
        purpose=_SETTING_PURPOSE, parent_model=_SETTING_PARENT, is_active=True,
    ).first()
    if not setting or not setting.config:
        return {'base_currency': 'USD', 'rates': {}, 'precision_convert': 4, 'precision_display': 2}
    return setting.config


def _save_config(config: dict):
    """Save updated config back to the Setting record."""
    Setting = apps.get_model('core', 'Setting')
    Setting.objects.filter(
        purpose=_SETTING_PURPOSE, parent_model=_SETTING_PARENT,
    ).update(config=config)


def get_base_currency() -> str:
    """Return the base currency code."""
    return _get_config().get('base_currency', 'USD')


def get_rate(currency_code: str) -> Optional[Decimal]:
    """Get the current exchange rate for a currency (base → foreign).

    Returns None if the currency is not configured.
    Returns Decimal('1') if currency matches base.
    """
    config = _get_config()
    if currency_code == config.get('base_currency', 'USD'):
        return Decimal('1')
    entry = config.get('rates', {}).get(currency_code.upper())
    if not entry:
        return None
    return Decimal(str(entry.get('rate', 1)))


def get_precision() -> tuple[int, int]:
    """Return (precision_convert, precision_display)."""
    config = _get_config()
    return config.get('precision_convert', 4), config.get('precision_display', 2)


def convert(
    amount: float,
    currency_code: str,
    to_base: bool = False,
    rate_override: Optional[float] = None,
) -> Decimal:
    """Convert between base currency and foreign currency.

    Args:
        amount: amount to convert
        currency_code: the foreign currency
        to_base: if True, convert foreign → base; if False, base → foreign
        rate_override: use this rate instead of the current Setting rate

    Returns:
        Converted amount as Decimal, rounded to conversion precision.
    """
    if rate_override is not None:
        rate = Decimal(str(rate_override))
    else:
        rate = get_rate(currency_code)
        if rate is None:
            logger.warning('No exchange rate for %s — returning amount unchanged', currency_code)
            return Decimal(str(amount))

    if rate == 0:
        return Decimal(str(amount))

    prec_convert, _ = get_precision()
    quantizer = Decimal(10) ** -prec_convert

    amt = Decimal(str(amount))
    if to_base:
        result = amt / rate
    else:
        result = amt * rate

    return result.quantize(quantizer, rounding=ROUND_HALF_UP)


def format_display(amount: Decimal, currency_code: str = '') -> str:
    """Format an amount for display with the display precision."""
    _, prec_display = get_precision()
    quantizer = Decimal(10) ** -prec_display
    formatted = amount.quantize(quantizer, rounding=ROUND_HALF_UP)
    if currency_code:
        return f'{currency_code} {formatted}'
    return str(formatted)


def set_rate(currency_code: str, rate: float, source: str = 'manual'):
    """Set or update an exchange rate.

    Args:
        currency_code: 3-letter currency code
        rate: rate to convert base → this currency
        source: 'manual', 'api', connection name
    """
    config = _get_config()
    rates = config.get('rates', {})
    rates[currency_code.upper()] = {
        'rate': rate,
        'dt_updated': _now_ms(),
        'source': source,
    }
    config['rates'] = rates
    config['dt_updated'] = _now_ms()
    config['source'] = source
    _save_config(config)
    logger.info('Exchange rate set: %s = %s (source: %s)', currency_code, rate, source)


def capture_rate(currency_code: str, transaction) -> Optional[float]:
    """Stamp the current exchange rate onto a transaction.

    Stores in the transaction's finance envelope as exchange_rate,
    exchange_currency and dt_exchange. Call this when creating
    an order/invoice for a foreign-currency customer.

    Args:
        currency_code: the customer's currency
        transaction: Order, Invoice, etc.

    Returns:
        The captured rate as float, or None if no rate found.
    """
    rate = get_rate(currency_code)
    if rate is None:
        return None

    rate_float = float(rate)

    # Stamp on the finance envelope (TransactionFinance)
    finance = dict(transaction.finance or {})
    finance['exchange_rate'] = rate_float
    finance['exchange_currency'] = currency_code
    finance['dt_exchange'] = _now_ms()
    transaction.finance = finance
    transaction.save(update_fields=['finance', 'dt_modified', 'version'])

    return rate_float
