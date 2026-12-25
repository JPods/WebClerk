"""The public catalogue search: this company's own published items, for a visitor with no login.

Off as shipped. The company turns it on in the company profile: ``config.webserving.public_search``
= true (Bill, 2026-12-25, Q645). Missing, or anything but true, is off. The switch is read in
one place, ``core/services/company_profile.public_catalogue_on``, and shuts the stranger's read of
items and of their pictures too.

It reads through the get verb as the anonymous visitor, so the rows are active items published at
the public level and the fields are ``access.PUBLIC_READ``. No Setting layout chooses a column and
no quantity is among them.

It asks no other store. Until 2026-12-25 it called each Company row's ``api_url`` with the token in
that row, and read this database directly for a row addressed to localhost. Asking other stores
comes back only through Connection records.
"""
import logging
import uuid

logger = logging.getLogger(__name__)

RESULT_LIMIT = 10


def search_catalogue(query: str, lat: float, lng: float, radius_miles: float) -> dict:
    """Published items matching ``query``. The location is where the visitor searched from; it
    goes to the search log (what people look for and do not find) and chooses nothing yet."""
    from apps.core.services.door import Actor
    from apps.core.services.get import read
    page = read(Actor.anonymous(), 'item', None, {'search': query, 'limit': RESULT_LIMIT})
    _log_search(query, lat, lng, radius_miles, page['total'])
    return {'query': query, 'items': page['results'], 'total': page['total']}


def _log_search(query, lat, lng, radius, results_count):
    """The log is in the webserving database; a search still answers when that is down."""
    from apps.webserving.models import SearchLog
    try:
        SearchLog.objects.create(
            ida=f'search-{uuid.uuid4().hex}', query=query[:500], latitude=lat, longitude=lng,
            radius_miles=radius, results_count=results_count)
    except Exception:
        logger.warning('Failed to log search', exc_info=True)
