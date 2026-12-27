"""Contact card: how many of the contacts its viewer sees can be reached, and how many cannot."""
from apps.core.services.dashboard.dd_card_metrics import card_metrics


def get_contact_health(actor) -> dict:
    return card_metrics({'model': 'contact', 'metrics': [
        {'agg': 'count', 'label': 'Count'},
        {'agg': 'count', 'label': 'Has Email', 'filters': {'email__isnull': False}},
        {'agg': 'count', 'label': 'Has Phone', 'filters': {'phone_id__isnull': False}},
        {'agg': 'count', 'label': 'No Email', 'filters': {'email__isnull': True}},
        {'agg': 'count', 'label': 'No Phone', 'filters': {'phone_id__isnull': True}},
        {'agg': 'count', 'label': 'No Either', 'filters': {'email__isnull': True, 'phone_id__isnull': True}},
    ]}, actor)
