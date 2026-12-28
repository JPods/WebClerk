"""Default choice lists for the transactions domain."""

from typing import Final, Tuple

Choice = Tuple[str, str]
ChoiceList = Tuple[Choice, ...]

TRANSACTION_STATUS_CHOICES: Final[ChoiceList] = (
    ("", "---------"),
    ("planned", "Planned"),
    ("signoff-request", "SignOff Request"),
    ("released", "Released"),
    ("in-progress", "In Progress"),
    ("on-hold", "On-hold"),
    ("consigned", "Consigned"),
    ("deferred", "Deferred"),
    ("complete", "Complete"),
    ("canceled", "Canceled"),
)

TRANSACTION_PARENT_MODEL_CHOICES: Final[ChoiceList] = (
    ("quote", "Quote"),
    ("order", "Order"),
    ("invoice", "Invoice"),
    ("purchase", "Purchase"),
    ("workorder", "Work Order"),
    ("requisition", "Requisition"),
)

PROJECT_STATUS_CHOICES: Final[ChoiceList] = (
    ("", "---------"),
    ("draft", "Draft"),
    ("active", "Active"),
    ("on-hold", "On-hold"),
    ("blocked", "Blocked"),
    ("done", "Done"),
    ("canceled", "Canceled"),
)

PROJECT_ATTENTION_CHOICES: Final[ChoiceList] = (
    ("", "---------"),
    ("low", "Low"),
    ("normal", "Normal"),
    ("high", "High"),
    ("critical", "Critical"),
)

CASH_GATEWAY_CHOICES: Final[ChoiceList] = (
    ("", "---------"),
    ("manual", "Manual"),
    ("spreedly", "Spreedly"),
)

CASH_STATUS_CHOICES: Final[ChoiceList] = (
    ("", "---------"),
    ("pending", "Pending"),
    ("processing", "Processing"),
    ("complete", "Complete"),
    ("failed", "Failed"),
    ("canceled", "Canceled"),
    ("refunded", "Refunded"),
    ("partially-refunded", "Partially Refunded"),
    ("refund-unknown", "Refund Unknown"),
    ("charge-unknown", "Charge Unknown"),
)
