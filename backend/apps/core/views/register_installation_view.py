"""Register a new WC3 installation with WCHQ.

Two endpoints:
    POST /wcapi/register-installation/           — register installation, create Contact + Customer
    POST /wcapi/register-installation/subscribe/ — record the subscription an installation asks for

Only an installation running as WCHQ answers (`WC_IS_HQ`, the switch instance/submit uses);
everywhere else both are 404. Both are public and rate-limited per visitor address
(REST_FRAMEWORK throttle rate 'registration').

Registration creates:
    On WCHQ: Contact, Customer (OrgBase), Connection (with the token's hash)
    Returns: that token, which the subscribe endpoint asks for

No login is asked for registration. Subscribe records what was asked and never records money:
a donation or a payment is a Cash row made through the cash door when a payment stands behind it.
"""
import hashlib
import json
import logging
import secrets
import uuid
from datetime import datetime, timezone

from django.http import JsonResponse
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from apps.core.services.access import new_record_level
from apps.core.views.instance_submit_view import IS_HQ
from apps.docs.views.share_view import SharedLinkThrottle

logger = logging.getLogger(__name__)

# One price (Bill, 2026-11-01): $9 per staff user a month. Alice counts is_staff.
# Community (free) = run your own Ollama, no cloud.
# Subscribed = WCHQ Alice, Claude when WCHQ calls it, and the support channel.
PRICE_PER_STAFF = 900  # cents


def calculate_monthly_price(staff_count: int) -> int:
    """$9 for each staff user."""
    return max(0, staff_count) * PRICE_PER_STAFF


def get_staff_count() -> int:
    """Count active staff users in the local database."""
    try:
        from django.contrib.auth import get_user_model
        User = get_user_model()
        return User.objects.filter(is_staff=True, is_active=True).count()
    except Exception:
        return 0


def _generate_athena_token(installation_id: str) -> str:
    """Generate a unique Athena token for an installation."""
    raw = f"{installation_id}:{secrets.token_hex(32)}:{datetime.now(timezone.utc).isoformat()}"
    return hashlib.sha256(raw.encode()).hexdigest()


class _HQPublic(APIView):
    """Public, WCHQ only, counted per visitor address (common/client_address.py)."""
    permission_classes = [AllowAny]
    authentication_classes = []          # anonymous: no session, so no CSRF coupling
    throttle_classes = [SharedLinkThrottle]
    throttle_scope = 'registration'
    http_method_names = ['post', 'options']


class RegisterInstallationView(_HQPublic):
    """POST /wcapi/register-installation/ — register a new installation.

    Body: {
        "installation_id": "uuid",
        "contact": {"name_first": "", "name_last": "", "email": ""},
        "company": {"name": "", "industry": "", "website": ""},
        "onboarding": {"goals": [], "pain_points": [], "data_sources": []},
        "tier": "community"
    }

    Creates Contact + Customer + Connection on WCHQ.
    Returns the token. Not WCHQ: 404.
    """

    def post(self, request):
        if not IS_HQ:
            return JsonResponse({'error': 'Not found'}, status=404)

        try:
            body = json.loads(request.body.decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        installation_id = body.get('installation_id', '')
        if not installation_id:
            return JsonResponse({'error': 'installation_id required'}, status=400)

        contact_data = body.get('contact', {})
        company_data = body.get('company', {})
        onboarding = body.get('onboarding', {})
        subscribed = body.get('subscribed', False)  # True = Alice cloud + support
        staff_count = body.get('staff_count', 0)
        price_monthly = calculate_monthly_price(staff_count) if subscribed else 0

        email = contact_data.get('email', '').strip()
        if not email:
            return JsonResponse({'error': 'contact.email required'}, status=400)

        # Generate Athena token
        athena_token = _generate_athena_token(installation_id)
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        now_ms = int(now.timestamp() * 1000)

        result = {
            'installation_id': installation_id,
            'token': athena_token,
            'dt_registered': now_iso,
            'subscribed': subscribed,
            'staff_count': staff_count,
            'price_monthly': price_monthly,
            'status': 'registered',
        }

        try:
            from apps.core.models import Contact
            from apps.orgs.models import OrgBase
            from apps.sync.models import Connection
            from apps.sync.services import connection_keys

            # Create Contact
            contact = Contact.objects.create(
                uuid=uuid.uuid4(),
                ida=f'wchq-{installation_id[:8]}',
                name_first=contact_data.get('name_first', ''),
                name_last=contact_data.get('name_last', ''),
                status='active',
                purpose='wchq-registration',
                security_level=new_record_level('contact'),
                config={
                    'installation_id': installation_id,
                    'onboarding': onboarding,
                },
                metadata={
                    'history': {
                        'created': {'dt': now_ms, 'source': 'wchq_registration'},
                    },
                    'wchq': {
                        'subscribed': subscribed,
                        'staff_count': staff_count,
                        'price_monthly': price_monthly,
                        'dt_registered': now_iso,
                    },
                },
            )
            result['contact_id'] = contact.id

            # Create email record if model supports it
            try:
                from apps.communications.models import Email
                Email.objects.create(
                    contact=contact,
                    email=email,
                    purpose='work',
                    is_active=True,
                )
            except Exception:
                # Store email in contact config if comm model not available
                contact.config['email'] = email
                contact.save(update_fields=['config'])

            # Create Customer (OrgBase)
            company_name = company_data.get('name', '') or f"{contact_data.get('name_first', '')} {contact_data.get('name_last', '')}".strip()
            customer = OrgBase.objects.create(
                uuid=uuid.uuid4(),
                ida=f'wchq-cust-{installation_id[:8]}',
                company=company_name,
                org_type='customer',
                status='active',
                contact_id=contact.pk,
                security_level=new_record_level('customer'),
                config={
                    'installation_id': installation_id,
                    'industry': company_data.get('industry', ''),
                    'website': company_data.get('website', ''),
                    'subscription': {
                        'subscribed': subscribed,
                        'staff_count': staff_count,
                        'dt_started': now_iso,
                        'price_monthly': price_monthly,
                    },
                },
                metadata={
                    'history': {
                        'created': {'dt': now_ms, 'source': 'wchq_registration'},
                    },
                },
            )
            result['customer_id'] = customer.id

            # Create Connection (Athena token link)
            connection = Connection.objects.create(
                uuid=uuid.uuid4(),
                ida=f'wchq-conn-{installation_id[:8]}',
                name=f"WCHQ: {company_name}",
                type='wchq-installation',
                status='active',
                # WC_HQ only compares it: the installation holds the token, WC_HQ its hash.
                encryption={connection_keys.REGISTRATION: connection_keys.token_hash(athena_token)},
                config={
                    'installation_id': installation_id,
                    'subscribed': subscribed,
                    'staff_count': staff_count,
                    'price_monthly': price_monthly,
                    'dt_registered': now_iso,
                    'contact_id': contact.id,
                    'customer_id': customer.id,
                },
            )
            result['connection_id'] = connection.id

            logger.info(
                "[WCHQ] Registration complete: %s company=%s subscribed=%s staff=%d price=$%.2f contact=%d customer=%d",
                installation_id[:12], company_name, subscribed, staff_count,
                price_monthly / 100, contact.id, customer.id,
            )

        except Exception as e:
            logger.exception("[WCHQ] Registration record creation failed")
            result['warning'] = f'Token issued but record creation failed: {e}'

        return JsonResponse(result, status=201)


class SubscriptionView(_HQPublic):
    """POST /wcapi/register-installation/subscribe/ — update subscription.

    Body: {
        "athena_token": "...",
        "subscribed": true,
        "donation_amount": 0
    }

    Alice reports staff_count automatically. WCHQ calculates price.
    Authenticated by the registration token. Updates the Connection and Customer. Not WCHQ: 404.

    No money is recorded here. A donation_amount is what the caller says it wishes to give:
    it is kept on the Connection's history as donation_requested and answered with
    donation_recorded false. No Cash row is made on a caller's word.
    """

    def post(self, request):
        if not IS_HQ:
            return JsonResponse({'error': 'Not found'}, status=404)

        try:
            body = json.loads(request.body.decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        athena_token = body.get('athena_token', '').strip()
        if not athena_token:
            return JsonResponse({'error': 'athena_token required'}, status=401)

        subscribed = body.get('subscribed', False)
        staff_count = body.get('staff_count', 0)
        donation_amount = body.get('donation_amount', 0)
        if isinstance(donation_amount, bool) or not isinstance(donation_amount, (int, float)):
            return JsonResponse({'error': 'donation_amount must be a number'}, status=400)
        donation_requested = donation_amount if donation_amount > 0 else 0
        price_monthly = calculate_monthly_price(staff_count) if subscribed else 0

        try:
            from apps.sync.models import Connection
            from apps.sync.services import connection_keys
            from apps.orgs.models import OrgBase

            conn = Connection.objects.filter(
                type='wchq-installation',
                **{f'encryption__{connection_keys.REGISTRATION}': connection_keys.token_hash(athena_token)},
                is_active=True,
            ).first()

            if not conn:
                return JsonResponse({'error': 'Invalid Athena token'}, status=401)

            now_iso = datetime.now(timezone.utc).isoformat()

            # Update Connection
            config = conn.config or {}
            old_subscribed = config.get('subscribed', False)
            old_staff = config.get('staff_count', 0)
            config['subscribed'] = subscribed
            config['staff_count'] = staff_count
            config['price_monthly'] = price_monthly
            config['dt_updated'] = now_iso
            config['history'] = config.get('history', [])
            entry = {
                'subscribed': subscribed,
                'staff_count': staff_count,
                'price_monthly': price_monthly,
                'dt': now_iso,
            }
            if donation_requested:
                entry['donation_requested'] = donation_requested     # asked, not paid
            config['history'].append(entry)
            conn.config = config
            conn.save(update_fields=['config'])

            # Update Customer
            customer_id = config.get('customer_id')
            if customer_id:
                try:
                    customer = OrgBase.objects.get(pk=customer_id)
                    cust_config = customer.config or {}
                    cust_config['subscription'] = {
                        'subscribed': subscribed,
                        'staff_count': staff_count,
                        'dt_updated': now_iso,
                        'price_monthly': price_monthly,
                    }
                    customer.config = cust_config
                    customer.save(update_fields=['config'])
                except OrgBase.DoesNotExist:
                    pass

            if donation_requested:
                logger.info("[WCHQ] Donation of %s asked, no cash recorded (installation=%s)",
                            donation_requested, config.get('installation_id', '?')[:12])

            logger.info(
                "[WCHQ] Subscription updated: subscribed=%s staff=%d price=$%.2f (installation=%s)",
                subscribed, staff_count, price_monthly / 100,
                config.get('installation_id', '?')[:12],
            )

            return JsonResponse({
                'status': 'ok',
                'subscribed': subscribed,
                'staff_count': staff_count,
                'price_monthly': price_monthly,
                'price_display': f"${price_monthly / 100:.2f}/mo",
                'dt_changed': now_iso,
                **({'donation_recorded': False} if donation_requested else {}),
            })

        except Exception as e:
            logger.exception("[WCHQ] Subscription change failed")
            return JsonResponse({'error': str(e)}, status=500)
