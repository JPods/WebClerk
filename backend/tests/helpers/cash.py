"""Cash as money moved: flow('-30') is 30 paid out, flow('30') is 30 received."""
from decimal import Decimal


def flow(amount) -> dict:
    amount = Decimal(str(amount))
    return {'amount': abs(amount), 'type': 'cash-out' if amount < 0 else 'cash-in'}
