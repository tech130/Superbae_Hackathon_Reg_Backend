import csv
import hashlib
import io
import json
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from rest_framework import generics, status
from rest_framework.authtoken.models import Token
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from registration_app.models import (
    ParticipantRegistration,
    PaymentTransaction,
    SiteActivityLog,
    UploadedSubmission,
    WebhookEventLog,
)
from registration_app import downloads
from registration_app.permissions import IsStaffAdmin
from registration_app.serializers import (
    AdminLoginSerializer,
    AdminSignupSerializer,
    AdminRegistrationSerializer,
    PaymentFailedReportSerializer,
    PaymentVerifySerializer,
    PublicRegistrationStatusSerializer,
    RegistrationCreateSerializer,
    SiteActivityLogSerializer,
    SiteActivityTrackSerializer,
    validate_uploaded_creative_file,
)
from registration_app.services import sheet_restore
from registration_app.services.email_service import EmailService
from registration_app.services.google_drive_service import (
    GoogleDriveIntegrationError,
    GoogleDriveService,
)
from registration_app.services.razorpay_service import (
    RazorpayConfigurationError,
    RazorpayService,
    RazorpayVerificationError,
)
from registration_app.services.registration_workflow import (
    DuplicatePaymentError,
    RegistrationWorkflowService,
)

logger = logging.getLogger(__name__)
User = get_user_model()


def _find_registration_by_lookup(lookup_value: str):
    cleaned = (lookup_value or '').strip().upper()
    if not cleaned:
        return None
    found = (
        ParticipantRegistration.objects.prefetch_related('submissions', 'payments')
        .filter(Q(registration_id=cleaned) | Q(checkout_reference=cleaned))
        .first()
    )
    if found:
        return found

    # The database is rebuilt with the container on some hosts, which kills every upload link
    # already emailed. The backup sheet survives that, so a miss is worth a second look there
    # before a paid participant is told their registration does not exist.
    return sheet_restore.restore(cleaned)


def _build_payment_session_payload(registration: ParticipantRegistration) -> dict:
    rzp = RazorpayService()
    txn = rzp.create_payment_for_registration(registration)
    is_dynamic = txn.payment_method_type == PaymentTransaction.METHOD_PAYMENT_LINK

    payload = {
        'checkout_reference': registration.checkout_reference,
        'registration_id': registration.registration_id,
        'payment_url': txn.razorpay_payment_link_url or rzp.static_payment_link,
        'payment_amount': int(settings.HACKATHON_FEE_INR),
        'amount_inr': settings.HACKATHON_FEE_INR,
        'amount_paise': settings.HACKATHON_FEE_PAISE,
        'currency': 'INR',
        'payment_status': txn.payment_status,
        'payment_method_type': txn.payment_method_type,
        'payment_reference_id': txn.payment_reference_id or registration.registration_id or registration.checkout_reference,
        'razorpay_payment_link_id': txn.razorpay_payment_link_id or '',
        'razorpay_order_id': txn.razorpay_order_id or '',
        'payment_link_url': txn.razorpay_payment_link_url or rzp.static_payment_link,
        'razorpay_configured': rzp.is_api_configured,
        'tracking_mode': 'DYNAMIC_PAYMENT_LINK' if is_dynamic else 'STATIC_PAYMENT_LINK',
        'payment_initiated': True,
    }
    if not is_dynamic:
        if rzp.force_static_link:
            payload['configuration_message'] = (
                'Using the configured SuperBae static Razorpay Payment Page because '
                'RAZORPAY_FORCE_STATIC_LINK is on. Static pages carry no per-payment '
                'reference_id, so payments must be reconciled manually. Turn the flag off '
                'to restore unique per-registration Payment Links.'
            )
        else:
            payload['configuration_message'] = (
                'Using configured SuperBae static Razorpay Payment Page. Configure SuperBae '
                'RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in backend .env to generate unique '
                'per-registration Payment Links with reference_id tracking.'
            )
    return payload


class PublicConfigView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        rzp = RazorpayService()
        return Response({
            'event_name': settings.HACKATHON_EVENT_NAME,
            'registration_fee_inr': settings.HACKATHON_FEE_INR,
            'cash_prize_inr': settings.HACKATHON_CASH_PRIZE_INR,
            'categories': [choice[0] for choice in ParticipantRegistration.CATEGORY_CHOICES],
            'roles': [choice[0] for choice in ParticipantRegistration.ROLE_CHOICES],
            'max_upload_size_mb': settings.MAX_UPLOAD_SIZE_MB,
            'allowed_extensions': sorted(settings.ALLOWED_UPLOAD_EXTENSIONS),
            'razorpay_configured': rzp.is_api_configured,
            'payment_link_configured': bool(rzp.static_payment_link or rzp.is_api_configured),
        })


class RegistrationCreateView(APIView):
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = RegistrationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        idempotency_key = (data.get('idempotency_key') or '').strip()
        if idempotency_key:
            existing_reg = ParticipantRegistration.objects.filter(
                idempotency_key=idempotency_key
            ).first()
            if existing_reg:
                payment_payload = _build_payment_session_payload(existing_reg)
                return Response(
                    {
                        'message': 'Existing registration retrieved.',
                        'duplicate_prevented': True,
                        'registration': PublicRegistrationStatusSerializer(existing_reg).data,
                        'payment': payment_payload,
                    },
                    status=status.HTTP_200_OK,
                )

        # Prevent duplicate confirmed registrations for the same email and category
        already_confirmed = ParticipantRegistration.objects.filter(
            email=data['email'],
            category=data['category'],
            registration_status=ParticipantRegistration.STATUS_CONFIRMED,
        ).exists()
        if already_confirmed:
            return Response(
                {
                    'detail': (
                        f'A confirmed registration already exists for {data["email"]} '
                        f'in the {data["category"]} category.'
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        uploaded_files = request.FILES.getlist('files') or request.FILES.getlist('file')
        # A file at registration time is optional now: participants upload their work to the shared
        # Drive folder linked from the confirmation email, after the payment clears. Setting
        # REQUIRE_SUBMISSION_FILE=1 restores the old behaviour.
        if not uploaded_files and settings.REQUIRE_SUBMISSION_FILE:
            return Response(
                {'file': ['Please upload your creative work file before submitting.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        validated_files = []
        for f in uploaded_files:
            file_meta = validate_uploaded_creative_file(f)
            validated_files.append((f, file_meta))

        with transaction.atomic():
            registration = ParticipantRegistration.objects.create(
                full_name=data['full_name'],
                category=data['category'],
                role=data['role'],
                email=data['email'],
                phone=data['phone'],
                portfolio_url=data.get('portfolio_url', ''),
                idempotency_key=idempotency_key or None,
                registration_status=ParticipantRegistration.STATUS_PENDING_PAYMENT,
            )
            for file_obj, meta in validated_files:
                UploadedSubmission.objects.create(
                    registration=registration,
                    original_file_name=meta['original_file_name'],
                    staged_file=file_obj,
                    file_type=meta['file_type'],
                    file_extension=meta['file_extension'],
                    file_size=meta['file_size'],
                    file_sha256=meta['file_sha256'],
                    upload_status=UploadedSubmission.UPLOAD_STAGED,
                )

        try:
            payment_payload = _build_payment_session_payload(registration)
        except RazorpayConfigurationError as exc:
            payment_payload = {
                'payment_initiated': False,
                'razorpay_configured': False,
                'static_payment_link': settings.RAZORPAY_PAYMENT_LINK,
                'configuration_message': str(exc),
            }
        except Exception as exc:
            logger.exception('Failed to create Razorpay payment link for %s: %s', registration.checkout_reference, exc)
            return Response(
                {
                    'detail': f'Registration staged as {registration.checkout_reference}, but payment initiation failed: {exc}',
                    'registration': PublicRegistrationStatusSerializer(registration).data,
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(
            {
                'message': 'Registration staged. Please complete the ₹99 registration fee payment to confirm.',
                'duplicate_prevented': False,
                'registration': PublicRegistrationStatusSerializer(registration).data,
                'payment': payment_payload,
            },
            status=status.HTTP_201_CREATED,
        )


class RegistrationSubmissionUploadView(APIView):
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, registration_id: str):
        registration = _find_registration_by_lookup(registration_id)
        if not registration:
            return Response({'detail': 'Registration not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Paid participants upload their work after payment, from the link in the confirmation
        # email, so a CONFIRMED registration is exactly the normal case here and must be allowed.
        # What is refused instead is piling on more files than the entry limit, which is the abuse
        # this endpoint is actually open to: it is unauthenticated by design, because a participant
        # arriving from their email has no account to sign in to.
        already = registration.submissions.count()
        limit = getattr(settings, 'MAX_SUBMISSIONS_PER_REGISTRATION', 10)
        if already >= limit:
            return Response(
                {'file': [f'This registration already has {already} file(s), the maximum allowed. '
                          f'Contact us if you need to replace your entry.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        uploaded_files = request.FILES.getlist('files') or request.FILES.getlist('file')
        if not uploaded_files:
            return Response(
                {'file': ['No submission file provided.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        validated = [(f, validate_uploaded_creative_file(f)) for f in uploaded_files]
        created = []
        with transaction.atomic():
            for f_obj, meta in validated:
                sub = UploadedSubmission.objects.create(
                    registration=registration,
                    original_file_name=meta['original_file_name'],
                    staged_file=f_obj,
                    file_type=meta['file_type'],
                    file_extension=meta['file_extension'],
                    file_size=meta['file_size'],
                    file_sha256=meta['file_sha256'],
                    upload_status=UploadedSubmission.UPLOAD_STAGED,
                )
                created.append(sub)

        # Once payment is verified, push straight to Drive so the participant gets a definite
        # "received" rather than a file sitting on the web server. If Drive is unreachable the file
        # is still safely staged and the admin's retry action picks it up, so the upload is not lost
        # and the participant is not asked to do it again.
        drive_uploaded = False
        drive_error = ''
        if registration.has_captured_payment():
            drive_service = GoogleDriveService()
            for sub in created:
                try:
                    drive_service.upload_submission_file(registration, sub)
                    drive_uploaded = True
                except GoogleDriveIntegrationError as exc:
                    drive_error = str(exc)
                    logger.warning('Drive upload failed for %s: %s', registration.pk, exc)

        registration.refresh_from_db()
        return Response(
            {
                'message': f'{len(created)} file(s) received.',
                'drive_uploaded': drive_uploaded,
                'drive_folder_url': registration.google_drive_folder_url or '',
                'warning': ('Your file reached us safely, but syncing to our archive is delayed. '
                            'No action is needed from you.') if drive_error else '',
                'registration': PublicRegistrationStatusSerializer(registration).data,
            },
            status=status.HTTP_201_CREATED,
        )


class RegistrationInitiatePaymentView(APIView):
    permission_classes = [AllowAny]

    def post(self, request, registration_id: str):
        registration = _find_registration_by_lookup(registration_id)
        if not registration:
            return Response({'detail': 'Registration not found.'}, status=status.HTTP_404_NOT_FOUND)

        if registration.registration_status == ParticipantRegistration.STATUS_CONFIRMED:
            return Response(
                {'detail': 'This registration is already confirmed.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if registration.payments.filter(payment_status=PaymentTransaction.STATUS_CAPTURED).exists():
            # Payment already verified — attempt Drive finalization instead of charging twice!
            workflow_result = RegistrationWorkflowService.retry_drive_and_finalize(registration)
            registration.refresh_from_db()
            return Response(
                {
                    'already_paid': True,
                    'workflow': workflow_result,
                    'registration': PublicRegistrationStatusSerializer(registration).data,
                },
                status=status.HTTP_200_OK,
            )

        try:
            payment_payload = _build_payment_session_payload(registration)
        except Exception as exc:
            return Response(
                {'detail': f'Unable to initiate Razorpay payment: {exc}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(
            {
                'already_paid': False,
                'registration': PublicRegistrationStatusSerializer(registration).data,
                'payment': payment_payload,
            },
            status=status.HTTP_200_OK,
        )


class RegistrationStatusView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, registration_id: str):
        registration = _find_registration_by_lookup(registration_id)
        if not registration:
            return Response({'detail': 'Registration ID not found.'}, status=status.HTTP_404_NOT_FOUND)

        async_mode = str(request.query_params.get('async', '')).strip().lower() in ('1', 'true', 'yes')

        if registration.registration_status in (
            ParticipantRegistration.STATUS_PENDING_PAYMENT,
            ParticipantRegistration.STATUS_PAYMENT_FAILED,
        ):
            rzp = RazorpayService()
            verified_data = rzp.fetch_verified_payment_for_registration(registration)
            if verified_data:
                try:
                    RegistrationWorkflowService.process_captured_payment(
                        registration=registration,
                        razorpay_payment_id=verified_data['razorpay_payment_id'],
                        razorpay_order_id=verified_data['razorpay_order_id'],
                        razorpay_payment_link_id=verified_data['razorpay_payment_link_id'],
                        payment_reference_id=verified_data['payment_reference_id'],
                        payment_method_type=PaymentTransaction.METHOD_PAYMENT_LINK,
                        defer_drive_upload=async_mode,
                    )
                    registration = ParticipantRegistration.objects.prefetch_related(
                        'submissions', 'payments'
                    ).get(pk=registration.pk)
                except DuplicatePaymentError as exc:
                    logger.warning(
                        'Duplicate payment rejected during API sync for %s: %s',
                        registration.registration_id or registration.checkout_reference,
                        exc,
                    )
        elif (
            async_mode
            and registration.registration_status == ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING
        ):
            has_failed_upload = registration.submissions.filter(
                upload_status=UploadedSubmission.UPLOAD_FAILED
            ).exists()
            if not has_failed_upload:
                RegistrationWorkflowService.trigger_async_drive_and_finalize(registration.pk)

        return Response(PublicRegistrationStatusSerializer(registration).data)


class PaymentVerifyView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PaymentVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        registration = _find_registration_by_lookup(data['registration_id'])
        if not registration:
            return Response({'detail': 'Registration not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Ensure order_id actually belongs to this registration
        matching_order = registration.payments.filter(
            razorpay_order_id=data['razorpay_order_id']
        ).exists()
        if not matching_order:
            return Response(
                {'detail': 'Razorpay order ID does not match this registration.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rzp = RazorpayService()
        try:
            rzp.verify_checkout_payment(
                razorpay_order_id=data['razorpay_order_id'],
                razorpay_payment_id=data['razorpay_payment_id'],
                razorpay_signature=data['razorpay_signature'],
            )
        except RazorpayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except RazorpayVerificationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            result = RegistrationWorkflowService.process_captured_payment(
                registration=registration,
                razorpay_payment_id=data['razorpay_payment_id'],
                razorpay_order_id=data['razorpay_order_id'],
                razorpay_signature=data['razorpay_signature'],
                payment_method_type=PaymentTransaction.METHOD_ORDER,
            )
        except DuplicatePaymentError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        registration.refresh_from_db()
        status_code = status.HTTP_200_OK if result['confirmed'] else status.HTTP_202_ACCEPTED
        return Response(
            {
                'verified': True,
                'confirmed': result['confirmed'],
                'drive_uploaded': result['drive_uploaded'],
                'email_sent': result['email_sent'],
                'error': result.get('error', ''),
                'registration': PublicRegistrationStatusSerializer(registration).data,
            },
            status=status_code,
        )


class PaymentFailedReportView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PaymentFailedReportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        registration = _find_registration_by_lookup(data['registration_id'])
        if not registration:
            return Response({'detail': 'Registration not found.'}, status=status.HTTP_404_NOT_FOUND)

        try:
            RegistrationWorkflowService.process_failed_payment(
                registration=registration,
                razorpay_payment_id=data.get('razorpay_payment_id', ''),
                razorpay_order_id=data.get('razorpay_order_id', ''),
                failure_reason=data.get('failure_reason') or 'Payment cancelled or failed',
            )
        except DuplicatePaymentError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        registration.refresh_from_db()
        return Response(
            {
                'message': 'Payment failure recorded.',
                'registration': PublicRegistrationStatusSerializer(registration).data,
            }
        )


@method_decorator(csrf_exempt, name='dispatch')
class RazorpayWebhookView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    parser_classes = [JSONParser]

    def post(self, request):
        raw_body = request.body
        signature = request.META.get('HTTP_X_RAZORPAY_SIGNATURE', '')
        rzp = RazorpayService()

        if not rzp.verify_webhook_signature(raw_body, signature):
            logger.warning('Rejected Razorpay webhook due to invalid or missing signature.')
            return Response({'detail': 'Invalid webhook signature.'}, status=status.HTTP_401_UNAUTHORIZED)

        try:
            payload = json.loads(raw_body.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return Response({'detail': 'Invalid JSON webhook payload.'}, status=status.HTTP_400_BAD_REQUEST)

        event_type = payload.get('event', '')
        event_id = (
            request.META.get('HTTP_X_RAZORPAY_EVENT_ID', '').strip()
            or hashlib.sha256(raw_body).hexdigest()
        )

        payload_data = payload.get('payload', {})
        payment_entity = (payload_data.get('payment') or {}).get('entity') or {}
        payment_link_entity = (payload_data.get('payment_link') or {}).get('entity') or {}
        payment_id = (payment_entity.get('id') or '').strip()
        payment_link_id = (
            payment_link_entity.get('id')
            or payment_entity.get('payment_link_id')
            or ''
        ).strip()
        pl_notes = payment_link_entity.get('notes') if isinstance(payment_link_entity.get('notes'), dict) else {}
        pay_notes = payment_entity.get('notes') if isinstance(payment_entity.get('notes'), dict) else {}
        payment_reference_id = (
            payment_link_entity.get('reference_id')
            or pl_notes.get('registration_id')
            or pay_notes.get('registration_id')
            or ''
        ).strip()

        with transaction.atomic():
            event_log, created = WebhookEventLog.objects.select_for_update().get_or_create(
                event_id=event_id,
                defaults={
                    'event_type': event_type,
                    'razorpay_payment_id': payment_id,
                    'payload': payload,
                    'processed': False,
                },
            )
            if not created and event_log.processed:
                return Response({'status': 'duplicate_ignored'}, status=status.HTTP_200_OK)

        try:
            registration = rzp.resolve_registration_from_webhook(payload)
        except RazorpayVerificationError as exc:
            event_log.processing_notes = f'Registration mapping conflict rejected: {exc}'
            event_log.processed = True
            event_log.save(update_fields=['processing_notes', 'processed'])
            logger.warning('Webhook %s (%s) rejected due to mapping conflict: %s', event_id, event_type, exc)
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if not registration:
            event_log.processing_notes = (
                'Could not deterministically resolve a ParticipantRegistration for this webhook event.'
            )
            event_log.processed = True
            event_log.save(update_fields=['processing_notes', 'processed'])
            logger.warning('Webhook %s (%s) unmatched to any registration.', event_id, event_type)
            return Response({'status': 'unmatched_registration'}, status=status.HTTP_202_ACCEPTED)

        try:
            if event_type in ('payment.captured', 'order.paid', 'payment_link.paid'):
                if not payment_id:
                    event_log.processing_notes = 'Rejected paid event missing payment entity id.'
                    event_log.processed = True
                    event_log.save(update_fields=['processing_notes', 'processed'])
                    return Response({'detail': 'Missing payment ID in webhook payload.'}, status=status.HTTP_400_BAD_REQUEST)

                if event_type == 'payment_link.paid':
                    pl_status = str(payment_link_entity.get('status', '')).lower()
                    if pl_status and pl_status != 'paid':
                        event_log.processing_notes = f'Rejected payment_link.paid with link status={pl_status}'
                        event_log.processed = True
                        event_log.save(update_fields=['processing_notes', 'processed'])
                        return Response({'detail': f'Payment link is not paid (status={pl_status}).'}, status=status.HTTP_400_BAD_REQUEST)

                actual_pay_status = str(payment_entity.get('status', '')).lower()
                if actual_pay_status != 'captured':
                    event_log.processing_notes = f'Rejected uncaptured payment status={actual_pay_status}'
                    event_log.processed = True
                    event_log.save(update_fields=['processing_notes', 'processed'])
                    return Response({'detail': f'Payment is not captured (status={actual_pay_status}).'}, status=status.HTTP_400_BAD_REQUEST)

                raw_amount = payment_entity.get('amount')
                if raw_amount is None:
                    raw_amount = payment_link_entity.get('amount_paid', 0)
                amount_paise = int(raw_amount or 0)
                currency = str(
                    payment_entity.get('currency') or payment_link_entity.get('currency') or ''
                ).upper()
                if amount_paise != settings.HACKATHON_FEE_PAISE or currency != 'INR':
                    event_log.processing_notes = (
                        f'Rejected amount/currency mismatch: {amount_paise} {currency}'
                    )
                    event_log.processed = True
                    event_log.save(update_fields=['processing_notes', 'processed'])
                    return Response({'status': 'amount_mismatch'}, status=status.HTTP_400_BAD_REQUEST)

                result = RegistrationWorkflowService.process_captured_payment(
                    registration=registration,
                    razorpay_payment_id=payment_id,
                    razorpay_order_id=payment_entity.get('order_id', ''),
                    razorpay_payment_link_id=payment_link_id,
                    payment_reference_id=payment_reference_id or registration.registration_id or registration.checkout_reference,
                    payment_method_type=(
                        PaymentTransaction.METHOD_PAYMENT_LINK
                        if (event_type == 'payment_link.paid' or payment_link_id)
                        else PaymentTransaction.METHOD_ORDER
                    ),
                    webhook_event_id=event_id,
                    webhook_payload=payload,
                )
                event_log.processing_notes = f'Processed captured payment: {result}'
            elif event_type == 'payment.failed':
                reason = (
                    payment_entity.get('error_description')
                    or payment_entity.get('error_reason')
                    or 'Razorpay webhook reported payment failure'
                )
                RegistrationWorkflowService.process_failed_payment(
                    registration=registration,
                    razorpay_payment_id=payment_id,
                    razorpay_order_id=payment_entity.get('order_id', ''),
                    razorpay_payment_link_id=payment_link_id,
                    payment_reference_id=payment_reference_id or registration.registration_id or registration.checkout_reference,
                    failure_reason=reason,
                    webhook_event_id=event_id,
                    webhook_payload=payload,
                )
                event_log.processing_notes = (
                    f'Recorded payment failure for {registration.registration_id or registration.checkout_reference}'
                )
            else:
                event_log.processing_notes = f'Ignored unhandled event type: {event_type}'

            event_log.processed = True
            event_log.save(update_fields=['processing_notes', 'processed'])
            return Response({'status': 'ok'}, status=status.HTTP_200_OK)
        except DuplicatePaymentError as exc:
            event_log.processing_notes = f'Duplicate payment conflict: {exc}'
            event_log.processed = True
            event_log.save(update_fields=['processing_notes', 'processed'])
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)


# ========================
# ADMIN API VIEWS
# ========================

def _apply_admin_registration_filters(queryset, params):
    latest_payment_subquery = PaymentTransaction.objects.filter(
        registration=OuterRef('pk')
    ).order_by('-created_at')

    queryset = queryset.annotate(
        annotated_payment_status=Subquery(latest_payment_subquery.values('payment_status')[:1])
    )

    search = (params.get('search') or '').strip()
    if search:
        queryset = queryset.filter(
            Q(full_name__icontains=search)
            | Q(email__icontains=search)
            | Q(registration_id__icontains=search)
            | Q(checkout_reference__icontains=search)
            | Q(phone__icontains=search)
        )

    category = (params.get('category') or '').strip()
    if category:
        queryset = queryset.filter(category=category)

    payment_status = (params.get('payment_status') or '').strip().upper()
    if payment_status:
        if payment_status == PaymentTransaction.STATUS_CAPTURED:
            queryset = queryset.filter(payments__payment_status=PaymentTransaction.STATUS_CAPTURED).distinct()
        elif payment_status == PaymentTransaction.STATUS_PENDING:
            queryset = queryset.filter(
                Q(annotated_payment_status=PaymentTransaction.STATUS_PENDING)
                | Q(annotated_payment_status__isnull=True)
            )
        elif payment_status == PaymentTransaction.STATUS_FAILED:
            queryset = queryset.filter(annotated_payment_status=PaymentTransaction.STATUS_FAILED)

    reg_status = (params.get('registration_status') or '').strip().upper()
    if reg_status:
        queryset = queryset.filter(registration_status=reg_status)

    include_unpaid = str(params.get('include_unpaid', '')).strip().lower() in ('1', 'true', 'yes')
    if (
        not include_unpaid
        and not reg_status
        and payment_status not in (PaymentTransaction.STATUS_PENDING, PaymentTransaction.STATUS_FAILED)
    ):
        queryset = queryset.filter(
            registration_status__in=[
                ParticipantRegistration.STATUS_CONFIRMED,
                ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING,
            ]
        )

    return queryset


class SubmissionDownloadView(APIView):
    """Download one uploaded entry, through a signed link.

    Unauthenticated on purpose: the link is meant to be clicked from a spreadsheet cell or an admin
    email, neither of which carries a session. The HMAC in the query string is what authorises it,
    so a wrong or edited token gets a 404 - the same answer as a file that does not exist, which
    avoids confirming which submission ids are real.
    """

    permission_classes = [AllowAny]

    def get(self, request, submission_id: int):
        token = request.query_params.get('t', '')
        if not downloads.token_is_valid(submission_id, token):
            raise Http404

        submission = UploadedSubmission.objects.filter(pk=submission_id).first()
        if submission is None or not submission.staged_file:
            raise Http404
        try:
            handle = submission.staged_file.open('rb')
        except (FileNotFoundError, OSError):
            # The file is recorded but gone from disk - on Render that happens to anything not yet
            # pushed to Drive, because the filesystem is wiped on every deploy.
            raise Http404

        response = FileResponse(handle, as_attachment=True,
                                filename=submission.original_file_name)
        response['Content-Type'] = submission.file_type or 'application/octet-stream'
        return response


class AdminSignupView(APIView):
    """Create a new full-access administrator.

    Open to unauthenticated callers by necessity - the first administrator has nobody to sign in as -
    so the signup code in ADMIN_SIGNUP_CODE is what actually guards it. With no code configured the
    endpoint refuses everything, which is the safe default for a deployment that never meant to
    offer signup at all.
    """

    permission_classes = [AllowAny]
    throttle_scope = 'admin_signup'

    def get_throttles(self):
        # Only the POST is rate limited. The GET below runs on every page load, so counting it
        # would let simply opening the signup page exhaust the budget without a single attempt.
        if self.request.method == 'GET':
            return []
        return super().get_throttles()

    def get(self, request):
        """Lets the signup page tell the visitor whether signup is open before they fill it in."""
        return Response({'enabled': bool(getattr(settings, 'ADMIN_SIGNUP_CODE', '').strip())})

    def post(self, request):
        serializer = AdminSignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        logger.info('New administrator created: %s', user.username)

        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                'token': token.key,
                'user': {
                    'id': user.id,
                    'username': user.username,
                    'email': user.email,
                    'is_staff': user.is_staff,
                    'is_superuser': user.is_superuser,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class AdminLoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = AdminLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username_input = serializer.validated_data['username'].strip()
        password = serializer.validated_data['password']

        user = authenticate(request, username=username_input, password=password)
        if user is None and '@' in username_input:
            matched_user = User.objects.filter(email__iexact=username_input).first()
            if matched_user:
                user = authenticate(request, username=matched_user.username, password=password)

        if user is None:
            return Response(
                {'detail': 'Invalid username or password.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not (user.is_active and (user.is_staff or user.is_superuser)):
            return Response(
                {'detail': 'You do not have administrator permissions to access this dashboard.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        token, _ = Token.objects.get_or_create(user=user)
        return Response({
            'token': token.key,
            'user': {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'is_staff': user.is_staff,
                'is_superuser': user.is_superuser,
            },
        })


class AdminLogoutView(APIView):
    permission_classes = [IsStaffAdmin]

    def post(self, request):
        if request.auth:
            request.auth.delete()
        return Response({'message': 'Logged out successfully.'})


class AdminMeView(APIView):
    permission_classes = [IsStaffAdmin]

    def get(self, request):
        user = request.user
        return Response({
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'is_staff': user.is_staff,
            'is_superuser': user.is_superuser,
        })


class AdminDashboardStatsView(APIView):
    permission_classes = [IsStaffAdmin]

    def get(self, request):
        paid_registrations_qs = ParticipantRegistration.objects.filter(
            registration_status__in=[
                ParticipantRegistration.STATUS_CONFIRMED,
                ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING,
            ]
        )
        total_registrations = paid_registrations_qs.count()
        confirmed_registrations = ParticipantRegistration.objects.filter(
            registration_status=ParticipantRegistration.STATUS_CONFIRMED
        ).count()
        pending_payments = ParticipantRegistration.objects.filter(
            registration_status=ParticipantRegistration.STATUS_PENDING_PAYMENT
        ).count()
        failed_payments = ParticipantRegistration.objects.filter(
            registration_status=ParticipantRegistration.STATUS_PAYMENT_FAILED
        ).count()
        upload_pending_registrations = ParticipantRegistration.objects.filter(
            registration_status=ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING
        ).count()

        collections_agg = PaymentTransaction.objects.filter(
            payment_status=PaymentTransaction.STATUS_CAPTURED
        ).aggregate(total=Sum('amount'))
        total_collections = collections_agg['total'] or Decimal('0.00')

        category_counts = (
            paid_registrations_qs.values('category')
            .annotate(count=Count('id'))
            .order_by('-count')
        )

        return Response({
            'total_registrations': total_registrations,
            'confirmed_registrations': confirmed_registrations,
            'pending_payments': pending_payments,
            'failed_payments': failed_payments,
            'upload_pending_registrations': upload_pending_registrations,
            'total_successful_collections': float(total_collections),
            'category_breakdown': list(category_counts),
        })


class AdminRegistrationListView(generics.ListAPIView):
    permission_classes = [IsStaffAdmin]
    serializer_class = AdminRegistrationSerializer

    def get_queryset(self):
        qs = ParticipantRegistration.objects.prefetch_related('payments', 'submissions').order_by('-registration_date')
        return _apply_admin_registration_filters(qs, self.request.query_params)


class AdminRegistrationDetailView(APIView):
    permission_classes = [IsStaffAdmin]

    def get(self, request, registration_id: str):
        registration = _find_registration_by_lookup(registration_id)
        if not registration:
            return Response({'detail': 'Registration not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(AdminRegistrationSerializer(registration).data)


class AdminRetryDriveUploadView(APIView):
    permission_classes = [IsStaffAdmin]

    def post(self, request, registration_id: str):
        registration = _find_registration_by_lookup(registration_id)
        if not registration:
            return Response({'detail': 'Registration not found.'}, status=status.HTTP_404_NOT_FOUND)

        result = RegistrationWorkflowService.retry_drive_and_finalize(registration)
        registration.refresh_from_db()
        status_code = status.HTTP_200_OK if result['confirmed'] else status.HTTP_422_UNPROCESSABLE_ENTITY
        return Response(
            {
                'workflow': result,
                'registration': AdminRegistrationSerializer(registration).data,
            },
            status=status_code,
        )


class AdminResendEmailView(APIView):
    permission_classes = [IsStaffAdmin]

    def post(self, request, registration_id: str):
        registration = _find_registration_by_lookup(registration_id)
        if not registration:
            return Response({'detail': 'Registration not found.'}, status=status.HTTP_404_NOT_FOUND)

        if registration.registration_status != ParticipantRegistration.STATUS_CONFIRMED:
            return Response(
                {'detail': 'Confirmation emails can only be sent for CONFIRMED registrations.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Allow explicit admin retry if previous send failed or force=true
        if request.data.get('force'):
            registration.confirmation_email_sent = False
            registration.save(update_fields=['confirmation_email_sent'])

        sent = EmailService.send_registration_confirmation(registration)
        registration.refresh_from_db()
        return Response({
            'email_sent': sent,
            'error': registration.last_email_error,
            'registration': AdminRegistrationSerializer(registration).data,
        })


class AdminExportView(APIView):
    permission_classes = [IsStaffAdmin]

    def get(self, request):
        file_type = (request.query_params.get('file_type') or 'csv').strip().lower()
        qs = ParticipantRegistration.objects.prefetch_related('payments', 'submissions').order_by('-registration_date')
        qs = _apply_admin_registration_filters(qs, request.query_params)
        serializer = AdminRegistrationSerializer(qs, many=True)
        rows = serializer.data

        headers = [
            'Registration ID',
            'Full Name',
            'Category',
            'Role',
            'Email',
            'Phone',
            'Portfolio URL',
            'Registration Status',
            'Payment Status',
            'Razorpay Payment ID',
            'Payment Reference ID',
            'Payment Amount (INR)',
            'Google Drive Folder URL',
            'Uploaded Files',
            'Email Sent',
            'Registration Date',
        ]

        formatted_rows = []
        for row in rows:
            file_names = ', '.join(sub['original_file_name'] for sub in row.get('submissions', []))
            formatted_rows.append([
                row.get('registration_id') or 'Pending (Not Assigned)',
                row['full_name'],
                row['category'],
                row['role'],
                row['email'],
                row['phone'],
                row['portfolio_url'],
                row['registration_status'],
                row['latest_payment_status'],
                row['razorpay_payment_id'],
                row.get('payment_reference_id') or row.get('checkout_reference') or '',
                row['payment_amount'],
                row['google_drive_folder_url'],
                file_names,
                'Yes' if row['confirmation_email_sent'] else 'No',
                timezone.localtime(
                    ParticipantRegistration.objects.get(pk=row['id']).registration_date
                ).strftime('%Y-%m-%d %H:%M:%S'),
            ])

        timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')

        if file_type == 'xlsx':
            wb = Workbook()
            ws = wb.active
            ws.title = 'Hackathon Registrations'
            ws.append(headers)

            header_fill = PatternFill(start_color='4F46E5', end_color='4F46E5', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True)
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = header_fill
                cell.font = header_font

            for r in formatted_rows:
                ws.append(r)

            for col in ws.columns:
                max_len = max((len(str(cell.value or '')) for cell in col), default=12)
                ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 48)

            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            response = HttpResponse(
                output.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )
            response['Content-Disposition'] = (
                f'attachment; filename="superbae_hackathon_registrations_{timestamp}.xlsx"'
            )
            return response

        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="superbae_hackathon_registrations_{timestamp}.csv"'
        )
        response.write('\ufeff')  # UTF-8 BOM for clean Excel CSV opening
        writer = csv.writer(response)
        writer.writerow(headers)
        for r in formatted_rows:
            writer.writerow(r)
        return response


def _extract_client_ip(request) -> str | None:
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        candidate = forwarded.split(',')[0].strip()
        if candidate:
            return candidate
    remote = (request.META.get('REMOTE_ADDR') or '').strip()
    return remote or None


def _summarize_visit_queryset(queryset) -> dict:
    total_visits = queryset.count()
    unique_identified = queryset.exclude(visitor_id='').values('visitor_id').distinct().count()
    anonymous_visits = queryset.filter(visitor_id='').count()
    unique_visitors = unique_identified + anonymous_visits
    returning_visitors = max(total_visits - unique_visitors, 0)
    return {
        'total_visits': total_visits,
        'unique_visitors': unique_visitors,
        'returning_visitors': returning_visitors,
    }


class SiteActivityTrackView(APIView):
    """Records public website visits and per-event Register button clicks."""

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = SiteActivityTrackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # Never count admin portal traffic as public website visitors.
        if data['path'].startswith('/admin'):
            return Response({'recorded': False, 'ignored': 'admin_path'}, status=status.HTTP_200_OK)

        is_returning = False
        if data['activity_type'] == SiteActivityLog.ACTIVITY_SITE_VISIT and data['visitor_id']:
            is_returning = SiteActivityLog.objects.filter(
                activity_type=SiteActivityLog.ACTIVITY_SITE_VISIT,
                visitor_id=data['visitor_id'],
            ).exists()

        user_agent = (request.META.get('HTTP_USER_AGENT') or '')[:500]
        SiteActivityLog.objects.create(
            activity_type=data['activity_type'],
            category=data['category'],
            visitor_id=data['visitor_id'],
            session_id=data['session_id'],
            is_returning_visitor=is_returning,
            path=data['path'],
            referrer=data['referrer'],
            user_agent=user_agent,
            ip_address=_extract_client_ip(request),
        )
        return Response({'recorded': True}, status=status.HTTP_201_CREATED)


class AdminAnalyticsView(APIView):
    """Centralized website visitor, event click, and activity log metrics for admins."""

    permission_classes = [IsStaffAdmin]

    def get(self, request):
        now = timezone.now()
        today_start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = now - timedelta(days=7)
        month_start = now - timedelta(days=30)

        visits_qs = SiteActivityLog.objects.filter(activity_type=SiteActivityLog.ACTIVITY_SITE_VISIT)
        overall_visits = _summarize_visit_queryset(visits_qs)
        daily_visits = _summarize_visit_queryset(visits_qs.filter(created_at__gte=today_start))
        weekly_visits = _summarize_visit_queryset(visits_qs.filter(created_at__gte=week_start))
        monthly_visits = _summarize_visit_queryset(visits_qs.filter(created_at__gte=month_start))

        click_counts = {
            row['category']: row['count']
            for row in (
                SiteActivityLog.objects.filter(activity_type=SiteActivityLog.ACTIVITY_EVENT_REGISTER_CLICK)
                .values('category')
                .annotate(count=Count('id'))
            )
        }
        completed_counts = {
            row['category']: row['count']
            for row in (
                ParticipantRegistration.objects.filter(
                    registration_status__in=[
                        ParticipantRegistration.STATUS_CONFIRMED,
                        ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING,
                    ]
                )
                .values('category')
                .annotate(count=Count('id'))
            )
        }

        categories = [choice[0] for choice in ParticipantRegistration.CATEGORY_CHOICES]
        event_breakdown = []
        total_form_opened = 0
        total_registrations_completed = 0
        for cat in categories:
            opened = int(click_counts.get(cat, 0))
            completed = int(completed_counts.get(cat, 0))
            rate = round((completed / opened) * 100, 1) if opened > 0 else 0.0
            total_form_opened += opened
            total_registrations_completed += completed
            event_breakdown.append({
                'category': cat,
                'form_opened': opened,
                'registration_completed': completed,
                'completion_rate': rate,
            })

        overall_rate = (
            round((total_registrations_completed / total_form_opened) * 100, 1)
            if total_form_opened > 0
            else 0.0
        )

        logs_qs = SiteActivityLog.objects.all().order_by('-created_at')
        activity_type = (request.query_params.get('activity_type') or '').strip().upper()
        if activity_type in (
            SiteActivityLog.ACTIVITY_SITE_VISIT,
            SiteActivityLog.ACTIVITY_EVENT_REGISTER_CLICK,
        ):
            logs_qs = logs_qs.filter(activity_type=activity_type)

        category = (request.query_params.get('category') or '').strip()
        if category:
            logs_qs = logs_qs.filter(category=category)

        search = (request.query_params.get('search') or '').strip()
        if search:
            logs_qs = logs_qs.filter(
                Q(visitor_id__icontains=search)
                | Q(session_id__icontains=search)
                | Q(category__icontains=search)
                | Q(path__icontains=search)
            )

        try:
            page = max(int(request.query_params.get('page') or 1), 1)
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(max(int(request.query_params.get('page_size') or 20), 1), 100)
        except (TypeError, ValueError):
            page_size = 20

        total_logs = logs_qs.count()
        offset = (page - 1) * page_size
        page_items = logs_qs[offset:offset + page_size]

        return Response({
            'visitors': {
                **overall_visits,
                'daily': daily_visits,
                'weekly': weekly_visits,
                'monthly': monthly_visits,
            },
            'events': {
                'total_form_opened': total_form_opened,
                'total_registrations_completed': total_registrations_completed,
                'overall_completion_rate': overall_rate,
                'breakdown': event_breakdown,
            },
            'logs': {
                'count': total_logs,
                'page': page,
                'page_size': page_size,
                'results': SiteActivityLogSerializer(page_items, many=True).data,
            },
        })

