import logging
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from apps.transactions.services.cash.spreedly_gateway import SpreedlyService
from apps.transactions.services.pricing.dual_pricing import get_dual_pricing_config

logger = logging.getLogger(__name__)


# Pay, refund and the gateway's webhook are commands on Cash (services/cash/cash_commands.py):
# POST /wcapi/cash/<id>/pay/, POST /wcapi/cash/<id>/refund/,
# POST /wcapi/cash/_receive/<provider>/ (Bill, 2026-09-24). How a payment stands is read as any record
# is: GET /wcapi/cash/<id>/, with what the caller's role may see of it.


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def gateway_config(request):
    """Return public gateway configuration for client-side SDK.

    Only exposes the environment_key (public, safe for iframes)
    and test_mode flag. NEVER exposes access_secret.
    """
    from apps.core.models import Setting
    from apps.transactions.services.cash.spreedly_gateway import NotSetUp
    from apps.sync.services.connections import ConnectionUnavailable, refusal
    from common.api_responses import api_response
    # The environment key (credentials.client_id) and test mode are on the Spreedly Connection in use;
    # the currency is the installation's, in Setting wc:cash_gateway with the manual accounts.
    try:
        service = SpreedlyService.from_connection()
        environment_key, test_mode, message = service.env_key, service.test_mode, ''
    except NotSetUp as e:
        # The card form shows these words in place of the card fields: the same ones a pay is refused with.
        from apps.transactions.services.cash.cash_commands import why_not
        environment_key, test_mode, message = '', True, why_not(e)
    except ConnectionUnavailable as e:
        logger.error('Card payments are off: %s', e)
        why = refusal(e)
        return api_response(success=False, status_code=why.status, message='Card payments are not available.',
                            error={'code': why.code, 'details': 'Card payments are not available.'})
    setting = Setting.objects.filter(purpose='wc:cash_gateway', is_active=True).first()
    gateway_response = {
        'environment_key': environment_key,
        'test_mode': test_mode,
        'why_not': message,
        'currency': ((setting.config if setting else None) or {}).get('currency', 'USD'),
    }

    # Include dual pricing config (public fields only — no GL accounts)
    dp_config = get_dual_pricing_config()
    gateway_response['dual_pricing'] = {
        'enabled': dp_config.get('enabled', False),
        'card_rate': dp_config.get('card_rate', 0),
        'disclosure_text': dp_config.get('disclosure_text', '').replace(
            '{rate}', f'{dp_config.get("card_rate", 0):.1f}'
        ),
        'exempt_methods': dp_config.get('exempt_methods', []),
    }

    return Response(gateway_response)
