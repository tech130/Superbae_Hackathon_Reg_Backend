import hashlib
import hmac
import logging
from decimal import Decimal
from typing import Optional

import razorpay
from django.conf import settings
from django.db.models import Q

from registration_app.models import ParticipantRegistration, PaymentTransaction

logger = logging.getLogger(__name__)


class RazorpayConfigurationError(Exception):
    """Raised when Razorpay API credentials or webhook secrets are missing."""


class RazorpayVerificationError(Exception):
    """Raised when Razorpay signature, mapping, or payment state verification fails."""


class RazorpayService:
    """
    Razorpay Payment Link integration using SuperBae's merchant setup.

    Supports:
      1. Dynamic Razorpay Payment Links API (`POST /v1/payment_links`) using SuperBae's
         `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` (same merchant account as the team-provided
         static link `https://rzp.io/rzp/R2TCWsxu`). Each registration receives a dedicated ₹99
         payment link bound 1-to-1 via `reference_id=registration.registration_id`,
         `notes.registration_id`, and `callback_url=/status/<registration_id>`.
      2. Configured team static payment link (`RAZORPAY_PAYMENT_LINK=https://rzp.io/rzp/R2TCWsxu`)
         retained as fallback when Razorpay API credentials are not yet configured.
         Note: Static Razorpay Payment Pages (`rzp.io/rzp/...`) do not natively accept a
         per-transaction `reference_id` via API, so deterministic per-registration webhook
         reconciliation requires either dynamic Payment Links API credentials on the SuperBae
         merchant account or explicit `registration_id` metadata in webhook `notes`.
    """

    def __init__(self):
        self.key_id = getattr(settings, 'RAZORPAY_KEY_ID', '').strip()
        self.key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '').strip()
        self.webhook_secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '').strip()
        self.static_payment_link = getattr(settings, 'RAZORPAY_PAYMENT_LINK', '').strip()
        self.force_static_link = bool(getattr(settings, 'RAZORPAY_FORCE_STATIC_LINK', False))

    @property
    def is_api_configured(self) -> bool:
        return bool(self.key_id and self.key_secret)

    @property
    def uses_dynamic_links(self) -> bool:
        """
        True when a fresh per-registration Payment Link is created for each participant.

        `RAZORPAY_FORCE_STATIC_LINK` turns this off even with API credentials present, so
        every participant is sent to the one configured `RAZORPAY_PAYMENT_LINK` page. That
        page carries no per-payment `reference_id`, so webhooks can no longer be matched to
        a registration automatically.
        """
        return self.is_api_configured and not self.force_static_link

    def get_client(self) -> razorpay.Client:
        if not self.is_api_configured:
            raise RazorpayConfigurationError(
                'Razorpay API credentials (RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET) are not configured '
                'in backend .env.'
            )
        return razorpay.Client(auth=(self.key_id, self.key_secret))

    def create_payment_for_registration(
        self,
        registration: ParticipantRegistration,
    ) -> PaymentTransaction:
        """
        Creates or reuses a pending PaymentTransaction for ₹99.
        - If SuperBae Razorpay API credentials are configured, creates a unique per-registration
          Razorpay Payment Link via `/v1/payment_links` bound to `registration_id`.
        - Otherwise, attaches the configured team static payment link (`RAZORPAY_PAYMENT_LINK`).
        """
        amount_paise = settings.HACKATHON_FEE_PAISE
        amount_inr = Decimal(settings.HACKATHON_FEE_INR)
        tracking_ref = registration.registration_id or registration.checkout_reference

        if self.uses_dynamic_links:
            existing_dynamic = (
                registration.payments.filter(
                    payment_status=PaymentTransaction.STATUS_PENDING,
                    payment_method_type=PaymentTransaction.METHOD_PAYMENT_LINK,
                    razorpay_payment_link_id__isnull=False,
                )
                .exclude(razorpay_payment_link_url='')
                .order_by('-created_at')
                .first()
            )
            if existing_dynamic:
                return existing_dynamic

            client = self.get_client()
            callback_url = f'{settings.FRONTEND_BASE_URL}/status/{tracking_ref}'
            notes = {
                'checkout_reference': registration.checkout_reference,
                'participant_name': registration.full_name,
                'category': registration.category,
                'event': settings.HACKATHON_EVENT_NAME,
            }
            if registration.registration_id:
                notes['registration_id'] = registration.registration_id
            if self.static_payment_link:
                notes['team_payment_link'] = self.static_payment_link

            link_payload = {
                'amount': amount_paise,
                'currency': 'INR',
                'accept_partial': False,
                'reference_id': tracking_ref,
                'description': f'{settings.HACKATHON_EVENT_NAME} Registration ({registration.category})',
                'customer': {
                    'name': registration.full_name,
                    'email': registration.email,
                    'contact': registration.phone,
                },
                'notify': {'sms': False, 'email': False},
                'reminder_enable': False,
                'notes': notes,
                'callback_url': callback_url,
                'callback_method': 'get',
            }
            link_resp = client.payment_link.create(data=link_payload)
            payment_link_id = link_resp.get('id') or None
            payment_link_url = (link_resp.get('short_url') or '').strip()
            if not payment_link_id or not payment_link_url:
                raise RazorpayConfigurationError(
                    'Razorpay Payment Links API returned an incomplete response without id or short_url.'
                )

            return PaymentTransaction.objects.create(
                registration=registration,
                razorpay_order_id=link_resp.get('order_id') or None,
                razorpay_payment_link_id=payment_link_id,
                razorpay_payment_link_url=payment_link_url,
                payment_reference_id=link_resp.get('reference_id') or tracking_ref,
                payment_method_type=PaymentTransaction.METHOD_PAYMENT_LINK,
                amount=amount_inr,
                currency='INR',
                payment_status=PaymentTransaction.STATUS_PENDING,
            )

        if not self.static_payment_link:
            raise RazorpayConfigurationError(
                'RAZORPAY_PAYMENT_LINK is not configured in backend .env.'
            )

        existing_static = (
            registration.payments.filter(
                payment_status=PaymentTransaction.STATUS_PENDING,
                payment_method_type=PaymentTransaction.METHOD_STATIC_LINK,
                razorpay_payment_link_url=self.static_payment_link,
            )
            .order_by('-created_at')
            .first()
        )
        if existing_static:
            return existing_static

        return PaymentTransaction.objects.create(
            registration=registration,
            razorpay_payment_link_url=self.static_payment_link,
            payment_reference_id=tracking_ref,
            payment_method_type=PaymentTransaction.METHOD_STATIC_LINK,
            amount=amount_inr,
            currency='INR',
            payment_status=PaymentTransaction.STATUS_PENDING,
        )

    def create_order_for_registration(
        self,
        registration: ParticipantRegistration,
        create_payment_link: bool = True,
    ) -> PaymentTransaction:
        """Backward-compatible wrapper delegating to `create_payment_for_registration`."""
        return self.create_payment_for_registration(registration)

    def verify_checkout_payment(
        self,
        razorpay_order_id: str,
        razorpay_payment_id: str,
        razorpay_signature: str,
    ) -> dict:
        """
        Verifies HMAC-SHA256 checkout signature AND queries Razorpay Payments API
        to confirm actual payment status == 'captured', amount == 9900 paise, currency == 'INR'.
        """
        if not self.is_api_configured:
            raise RazorpayConfigurationError(
                'Razorpay API credentials are not configured; cannot verify payment.'
            )

        if not razorpay_order_id or not razorpay_payment_id or not razorpay_signature:
            raise RazorpayVerificationError(
                'Missing razorpay_order_id, razorpay_payment_id, or razorpay_signature.'
            )

        expected_sig = hmac.new(
            self.key_secret.encode('utf-8'),
            f'{razorpay_order_id}|{razorpay_payment_id}'.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(expected_sig, razorpay_signature):
            raise RazorpayVerificationError('Invalid Razorpay payment signature.')

        client = self.get_client()
        try:
            payment = client.payment.fetch(razorpay_payment_id)
        except Exception as exc:
            raise RazorpayVerificationError(
                f'Unable to fetch payment details from Razorpay API: {exc}'
            ) from exc

        if payment.get('order_id') != razorpay_order_id:
            raise RazorpayVerificationError(
                'Payment order_id mismatch when verifying against Razorpay API.'
            )

        status = payment.get('status')
        if status == 'authorized':
            try:
                payment = client.payment.capture(
                    razorpay_payment_id,
                    settings.HACKATHON_FEE_PAISE,
                    {'currency': 'INR'},
                )
                status = payment.get('status')
            except Exception as exc:
                raise RazorpayVerificationError(
                    f'Payment is authorized but capture failed: {exc}'
                ) from exc

        if status != 'captured':
            raise RazorpayVerificationError(
                f'Payment is not captured yet (current Razorpay status: {status}).'
            )

        if int(payment.get('amount', 0)) != settings.HACKATHON_FEE_PAISE:
            raise RazorpayVerificationError(
                f'Unexpected payment amount: expected {settings.HACKATHON_FEE_PAISE} paise, '
                f'got {payment.get("amount")}.'
            )

        if str(payment.get('currency', '')).upper() != 'INR':
            raise RazorpayVerificationError(
                f'Unexpected payment currency: {payment.get("currency")}.'
            )

        return payment

    def verify_webhook_signature(self, raw_body: bytes, signature: str) -> bool:
        """
        Verifies X-Razorpay-Signature header using RAZORPAY_WEBHOOK_SECRET on exact raw bytes.
        Fails closed when RAZORPAY_WEBHOOK_SECRET is missing.
        """
        if not self.webhook_secret or not signature:
            return False
        expected = hmac.new(
            self.webhook_secret.encode('utf-8'),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature.strip())

    def fetch_verified_payment_for_registration(
        self,
        registration: ParticipantRegistration,
    ) -> Optional[dict]:
        """
        Server-to-server verification using RAZORPAY_KEY_ID & RAZORPAY_KEY_SECRET:
        Queries Razorpay Payment Links API (`GET /v1/payment_links/{id}`) directly so
        local environments (without a public webhook tunnel) and status refreshes can
        reliably verify payment without ever trusting browser query parameters.
        """
        if not self.is_api_configured:
            return None

        pending_txns = list(
            registration.payments.filter(
                razorpay_payment_link_id__isnull=False,
            )
            .exclude(razorpay_payment_link_id='')
            .order_by('-created_at')[:3]
        )
        if not pending_txns:
            return None

        client = self.get_client()
        for txn in pending_txns:
            link_id = txn.razorpay_payment_link_id
            try:
                link_data = client.payment_link.fetch(link_id)
            except Exception as exc:
                logger.warning(
                    'Razorpay payment_link.fetch(%s) failed for %s: %s',
                    link_id,
                    registration.registration_id,
                    exc,
                )
                continue

            allowed_refs = {
                r.upper()
                for r in (registration.registration_id, registration.checkout_reference)
                if r
            }
            ref_id = (link_data.get('reference_id') or '').strip().upper()
            if ref_id and ref_id not in allowed_refs:
                logger.warning(
                    'Razorpay link %s reference_id %s not in %s; skipping.',
                    link_id,
                    ref_id,
                    allowed_refs,
                )
                continue

            if str(link_data.get('status', '')).lower() != 'paid':
                continue

            if int(link_data.get('amount_paid', 0)) != settings.HACKATHON_FEE_PAISE:
                continue

            if str(link_data.get('currency', '')).upper() != 'INR':
                continue

            payments_list = link_data.get('payments') or []
            captured_payment = None
            for p in payments_list:
                if (
                    str(p.get('status', '')).lower() == 'captured'
                    and int(p.get('amount', 0)) == settings.HACKATHON_FEE_PAISE
                    and str(p.get('currency', 'INR')).upper() == 'INR'
                ):
                    captured_payment = p
                    break

            if not captured_payment:
                continue

            payment_id = (captured_payment.get('payment_id') or '').strip()
            if not payment_id:
                continue

            return {
                'razorpay_payment_id': payment_id,
                'razorpay_payment_link_id': link_id,
                'razorpay_order_id': link_data.get('order_id') or txn.razorpay_order_id or '',
                'payment_reference_id': ref_id or registration.checkout_reference,
                'raw_link_data': link_data,
            }

        return None

    @staticmethod
    def _extract_notes_dict(entity: dict) -> dict:
        notes = entity.get('notes')
        return notes if isinstance(notes, dict) else {}

    @classmethod
    def resolve_registration_from_webhook(cls, payload: dict) -> Optional[ParticipantRegistration]:
        """
        Deterministically resolves the target ParticipantRegistration from a Razorpay webhook payload.
        NEVER resolves using email addresses alone, preventing cross-participant misattribution.

        Precedence & cross-checks:
          1. Extract explicit `reference_id` / `notes.registration_id` from `payment_link` or `payment`.
          2. Match PaymentTransaction by `razorpay_payment_link_id` (`payment_link.entity.id` or
             `payment.entity.payment_link_id`). If an explicit registration reference is also present,
             verify it matches the transaction's registration.
          3. Match PaymentTransaction by `razorpay_order_id` (`payment.entity.order_id`), verifying
             any explicit registration reference matches.
          4. Match `ParticipantRegistration` directly by explicit `reference_id` or `notes.registration_id`.
        """
        payload_data = payload.get('payload', {})
        payment_entity = (payload_data.get('payment') or {}).get('entity') or {}
        payment_link_entity = (payload_data.get('payment_link') or {}).get('entity') or {}

        pl_notes = cls._extract_notes_dict(payment_link_entity)
        pay_notes = cls._extract_notes_dict(payment_entity)

        ref_candidates = []
        for candidate in (
            payment_link_entity.get('reference_id'),
            pl_notes.get('registration_id'),
            pl_notes.get('checkout_reference'),
            pay_notes.get('registration_id'),
            pay_notes.get('checkout_reference'),
        ):
            if isinstance(candidate, str) and candidate.strip():
                ref_candidates.append(candidate.strip().upper())

        unique_refs = set(ref_candidates)
        if len(unique_refs) > 1:
            # Allow a registration to have both checkout_reference (CHK-...) and registration_id (SBH...)
            matched_regs = set(
                ParticipantRegistration.objects.filter(
                    Q(registration_id__in=unique_refs) | Q(checkout_reference__in=unique_refs)
                ).values_list('pk', flat=True)
            )
            if len(matched_regs) != 1:
                raise RazorpayVerificationError(
                    f'Conflicting registration references in webhook payload: {sorted(unique_refs)}'
                )
        explicit_ref = next(iter(unique_refs), '')

        def _matches_reg(reg: ParticipantRegistration, ref: str) -> bool:
            return ref in {
                x.upper() for x in (reg.registration_id, reg.checkout_reference) if x
            }

        link_id = (
            payment_link_entity.get('id')
            or payment_entity.get('payment_link_id')
            or ''
        ).strip()
        if link_id:
            txn = PaymentTransaction.objects.select_related('registration').filter(
                razorpay_payment_link_id=link_id
            ).first()
            if txn:
                if explicit_ref and not _matches_reg(txn.registration, explicit_ref):
                    owner_ref = txn.registration.registration_id or txn.registration.checkout_reference
                    raise RazorpayVerificationError(
                        f'Webhook reference_id {explicit_ref} does not match '
                        f'payment link owner {owner_ref}.'
                    )
                return txn.registration

        order_id = (payment_entity.get('order_id') or '').strip()
        if order_id:
            txn = PaymentTransaction.objects.select_related('registration').filter(
                razorpay_order_id=order_id
            ).first()
            if txn:
                if explicit_ref and not _matches_reg(txn.registration, explicit_ref):
                    owner_ref = txn.registration.registration_id or txn.registration.checkout_reference
                    raise RazorpayVerificationError(
                        f'Webhook reference {explicit_ref} does not match '
                        f'order owner {owner_ref}.'
                    )
                return txn.registration

        if explicit_ref:
            return ParticipantRegistration.objects.filter(
                Q(registration_id=explicit_ref) | Q(checkout_reference=explicit_ref)
            ).first()

        return None
