import logging
import threading
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone

from registration_app.models import (
    ParticipantRegistration,
    PaymentTransaction,
    UploadedSubmission,
)
from registration_app.services.email_service import EmailService
from registration_app.services.google_drive_service import (
    GoogleDriveIntegrationError,
    GoogleDriveService,
)
from registration_app.services import sheet_backup

logger = logging.getLogger(__name__)


class DuplicatePaymentError(Exception):
    """Raised when a Razorpay payment ID is already bound to a different registration."""


_IN_FLIGHT_FINALIZE_LOCK = threading.Lock()
_IN_FLIGHT_FINALIZE_IDS: set[int] = set()


def _mirror_to_sheet_now(registration) -> None:
    """Write the confirmed registration to the backup sheet without deferring it.

    Every other save mirrors on a daemon thread, which is fine for an edit that can be redone.
    This one cannot: the host sleeps when idle and rebuilds its disk on deploy, so a thread
    killed mid-write loses the row with no database left to replay it from. This is also the
    row the participant's email is generated from, so it is worth waiting the extra moment.
    """
    try:
        sheet_backup.send(registration)
    except Exception:  # pragma: no cover - send() already swallows, this is belt and braces
        logger.exception('Sheet backup raised while confirming %s', registration.pk)


class RegistrationWorkflowService:
    """
    Coordinates atomic, idempotent post-payment verification:
      1. Records verified Razorpay payment (preventing duplicate payment ID reuse).
      2. Uploads all required submission files into ParticipantName_Category in Google Drive.
      3. Marks registration CONFIRMED ONLY after payment is verified AND all Drive uploads succeed.
      4. Sends confirmation email exactly once upon CONFIRMED status.
    """

    @staticmethod
    def _upload_all_submissions_and_finalize(registration: ParticipantRegistration) -> dict:
        submissions = list(
            UploadedSubmission.objects.filter(registration=registration).order_by('created_at')
        )
        if not submissions:
            # Nothing was attached at registration, which is the normal path now: the participant
            # uploads to the shared Drive folder linked from the confirmation email. Waiting for a
            # file here would strand a paid registration at PAYMENT_VERIFIED_UPLOAD_PENDING and the
            # confirmation email - the one carrying the upload link - would never be sent.
            if settings.REQUIRE_SUBMISSION_FILE:
                registration.registration_status = ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING
                registration.save(update_fields=['registration_status', 'updated_at'])
                return {
                    'confirmed': False,
                    'drive_uploaded': False,
                    'email_sent': False,
                    'error': 'No submission file associated with this registration.',
                }
            registration.assign_official_registration_id()
            registration.registration_status = ParticipantRegistration.STATUS_CONFIRMED
            registration.save(update_fields=['registration_status', 'updated_at'])
            _mirror_to_sheet_now(registration)
            email_sent = EmailService.send_registration_confirmation(registration)
            return {
                'confirmed': True,
                'drive_uploaded': False,
                'email_sent': email_sent,
                'error': '' if email_sent else 'Confirmation email could not be sent.',
            }

        drive_service = GoogleDriveService()
        drive_errors = []

        for sub in submissions:
            if sub.upload_status == UploadedSubmission.UPLOAD_UPLOADED and sub.google_drive_file_id:
                continue
            try:
                drive_service.upload_submission_file(registration, sub)
            except GoogleDriveIntegrationError as exc:
                drive_errors.append(f'{sub.original_file_name}: {exc}')

        fresh_submissions = UploadedSubmission.objects.filter(registration=registration)
        all_uploaded = all(
            s.upload_status == UploadedSubmission.UPLOAD_UPLOADED and bool(s.google_drive_file_id)
            for s in fresh_submissions
        )

        if not all_uploaded or drive_errors:
            registration.registration_status = ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING
            registration.save(update_fields=['registration_status', 'updated_at'])
            return {
                'confirmed': False,
                'drive_uploaded': False,
                'email_sent': False,
                'error': '; '.join(drive_errors) or 'Google Drive upload did not complete for all files.',
            }

        registration.assign_official_registration_id()
        registration.registration_status = ParticipantRegistration.STATUS_CONFIRMED
        registration.save(update_fields=['registration_status', 'updated_at'])
        _mirror_to_sheet_now(registration)

        email_sent = EmailService.send_registration_confirmation(registration)
        return {
            'confirmed': True,
            'drive_uploaded': True,
            'email_sent': email_sent,
            'error': '' if email_sent else registration.last_email_error,
        }

    @classmethod
    def process_captured_payment(
        cls,
        registration: ParticipantRegistration,
        razorpay_payment_id: str,
        razorpay_order_id: str = '',
        razorpay_payment_link_id: str = '',
        payment_reference_id: str = '',
        razorpay_signature: str = '',
        payment_method_type: str = PaymentTransaction.METHOD_PAYMENT_LINK,
        webhook_event_id: str = '',
        webhook_payload: Optional[dict] = None,
        defer_drive_upload: bool = False,
    ) -> dict:
        """
        Idempotently records a verified captured payment and executes Drive upload + email confirmation.
        """
        with transaction.atomic():
            locked_reg = ParticipantRegistration.objects.select_for_update().get(pk=registration.pk)

            existing_by_payment_id = PaymentTransaction.objects.select_for_update().filter(
                razorpay_payment_id=razorpay_payment_id
            ).first()

            if existing_by_payment_id:
                if existing_by_payment_id.registration_id != locked_reg.id:
                    other_ref = (
                        existing_by_payment_id.registration.registration_id
                        or existing_by_payment_id.registration.checkout_reference
                    )
                    raise DuplicatePaymentError(
                        f'Razorpay payment {razorpay_payment_id} is already associated with '
                        f'registration {other_ref}.'
                    )
                txn = existing_by_payment_id
            else:
                txn = None
                if razorpay_payment_link_id:
                    txn = PaymentTransaction.objects.select_for_update().filter(
                        razorpay_payment_link_id=razorpay_payment_link_id,
                        registration=locked_reg,
                    ).first()
                if txn is None and razorpay_order_id:
                    txn = PaymentTransaction.objects.select_for_update().filter(
                        razorpay_order_id=razorpay_order_id,
                        registration=locked_reg,
                    ).first()
                if txn is None:
                    txn = (
                        PaymentTransaction.objects.select_for_update()
                        .filter(
                            registration=locked_reg,
                            payment_status=PaymentTransaction.STATUS_PENDING,
                        )
                        .order_by('-created_at')
                        .first()
                    )
                if txn is None:
                    txn = PaymentTransaction.objects.create(
                        registration=locked_reg,
                        razorpay_order_id=razorpay_order_id or None,
                        razorpay_payment_link_id=razorpay_payment_link_id or None,
                        payment_reference_id=(
                            payment_reference_id
                            or locked_reg.registration_id
                            or locked_reg.checkout_reference
                        ),
                        payment_method_type=payment_method_type,
                        amount=Decimal(settings.HACKATHON_FEE_INR),
                        currency='INR',
                    )

            txn.razorpay_payment_id = razorpay_payment_id
            if razorpay_order_id and not txn.razorpay_order_id:
                txn.razorpay_order_id = razorpay_order_id
            if razorpay_payment_link_id and not txn.razorpay_payment_link_id:
                txn.razorpay_payment_link_id = razorpay_payment_link_id
            if payment_reference_id:
                txn.payment_reference_id = payment_reference_id
            elif not txn.payment_reference_id:
                txn.payment_reference_id = locked_reg.registration_id or locked_reg.checkout_reference
            if razorpay_signature:
                txn.razorpay_signature = razorpay_signature
            txn.payment_status = PaymentTransaction.STATUS_CAPTURED
            txn.verified_at = txn.verified_at or timezone.now()
            txn.failure_reason = ''
            if webhook_event_id:
                txn.webhook_event_id = webhook_event_id
                txn.webhook_processed = True
            if webhook_payload is not None:
                txn.webhook_payload = webhook_payload
            txn.save()

            # If already confirmed and email sent, short-circuit idempotently
            if (
                locked_reg.registration_status == ParticipantRegistration.STATUS_CONFIRMED
                and locked_reg.confirmation_email_sent
                and locked_reg.google_drive_folder_id
            ):
                return {
                    'confirmed': True,
                    'drive_uploaded': True,
                    'email_sent': True,
                    'already_processed': True,
                    'error': '',
                }

            if defer_drive_upload:
                if locked_reg.registration_status != ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING:
                    locked_reg.registration_status = ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING
                    locked_reg.save(update_fields=['registration_status', 'updated_at'])
                reg_pk = locked_reg.pk
                transaction.on_commit(lambda: cls.trigger_async_drive_and_finalize(reg_pk))
                return {
                    'confirmed': False,
                    'drive_uploaded': False,
                    'email_sent': False,
                    'already_processed': False,
                    'processing_async': True,
                    'error': '',
                }

        # Run Drive upload & email outside row lock on DB so external HTTP calls don't hold SQLite lock,
        # then re-acquire lock to update final status cleanly.
        result = cls._upload_all_submissions_and_finalize(registration)
        result['already_processed'] = False
        return result

    @classmethod
    def process_failed_payment(
        cls,
        registration: ParticipantRegistration,
        razorpay_payment_id: str = '',
        razorpay_order_id: str = '',
        razorpay_payment_link_id: str = '',
        payment_reference_id: str = '',
        failure_reason: str = 'Payment failed',
        webhook_event_id: str = '',
        webhook_payload: Optional[dict] = None,
    ) -> None:
        with transaction.atomic():
            locked_reg = ParticipantRegistration.objects.select_for_update().get(pk=registration.pk)

            # Never downgrade an already confirmed registration or captured payment
            if locked_reg.registration_status == ParticipantRegistration.STATUS_CONFIRMED:
                return
            if locked_reg.payments.filter(payment_status=PaymentTransaction.STATUS_CAPTURED).exists():
                return

            txn = None
            if razorpay_payment_id:
                existing = PaymentTransaction.objects.filter(razorpay_payment_id=razorpay_payment_id).first()
                if existing and existing.registration_id != locked_reg.id:
                    raise DuplicatePaymentError(
                        f'Razorpay payment {razorpay_payment_id} belongs to another registration.'
                    )
                txn = existing

            if txn is None and razorpay_payment_link_id:
                txn = PaymentTransaction.objects.filter(
                    razorpay_payment_link_id=razorpay_payment_link_id,
                    registration=locked_reg,
                ).first()

            if txn is None and razorpay_order_id:
                txn = PaymentTransaction.objects.filter(
                    razorpay_order_id=razorpay_order_id,
                    registration=locked_reg,
                ).first()

            if txn is None:
                txn = (
                    PaymentTransaction.objects.filter(
                        registration=locked_reg,
                        payment_status=PaymentTransaction.STATUS_PENDING,
                    )
                    .order_by('-created_at')
                    .first()
                )

            if txn is None:
                txn = PaymentTransaction.objects.create(
                    registration=locked_reg,
                    razorpay_order_id=razorpay_order_id or None,
                    razorpay_payment_link_id=razorpay_payment_link_id or None,
                    payment_reference_id=(
                        payment_reference_id
                        or locked_reg.registration_id
                        or locked_reg.checkout_reference
                    ),
                    amount=Decimal(settings.HACKATHON_FEE_INR),
                    currency='INR',
                )

            if razorpay_payment_id:
                txn.razorpay_payment_id = razorpay_payment_id
            if razorpay_payment_link_id and not txn.razorpay_payment_link_id:
                txn.razorpay_payment_link_id = razorpay_payment_link_id
            if payment_reference_id:
                txn.payment_reference_id = payment_reference_id
            elif not txn.payment_reference_id:
                txn.payment_reference_id = locked_reg.registration_id or locked_reg.checkout_reference
            txn.payment_status = PaymentTransaction.STATUS_FAILED
            txn.failure_reason = failure_reason[:1000]
            if webhook_event_id:
                txn.webhook_event_id = webhook_event_id
                txn.webhook_processed = True
            if webhook_payload is not None:
                txn.webhook_payload = webhook_payload
            txn.save()

            locked_reg.registration_status = ParticipantRegistration.STATUS_PAYMENT_FAILED
            locked_reg.save(update_fields=['registration_status', 'updated_at'])

    @classmethod
    def retry_drive_and_finalize(cls, registration: ParticipantRegistration) -> dict:
        """
        Safely retries Google Drive upload and finalizes confirmation + email ONLY if payment is CAPTURED.
        """
        has_captured = registration.payments.filter(
            payment_status=PaymentTransaction.STATUS_CAPTURED
        ).exists()
        if not has_captured:
            return {
                'confirmed': False,
                'drive_uploaded': False,
                'email_sent': False,
                'error': 'Cannot upload submissions or confirm registration without a verified captured payment.',
            }
        return cls._upload_all_submissions_and_finalize(registration)

    @classmethod
    def trigger_async_drive_and_finalize(cls, registration_pk: int) -> bool:
        """
        Spawns at most one background daemon thread per registration to finish
        Google Drive upload, assign SBH2026XXXX, and send confirmation email.
        """
        with _IN_FLIGHT_FINALIZE_LOCK:
            if registration_pk in _IN_FLIGHT_FINALIZE_IDS:
                return False
            _IN_FLIGHT_FINALIZE_IDS.add(registration_pk)

        def _worker():
            try:
                close_old_connections()
                reg = ParticipantRegistration.objects.filter(pk=registration_pk).first()
                if reg and reg.registration_status != ParticipantRegistration.STATUS_CONFIRMED:
                    cls.retry_drive_and_finalize(reg)
            except Exception as exc:
                logger.exception(
                    'Async Drive/email finalization failed for registration pk=%s: %s',
                    registration_pk,
                    exc,
                )
            finally:
                with _IN_FLIGHT_FINALIZE_LOCK:
                    _IN_FLIGHT_FINALIZE_IDS.discard(registration_pk)
                close_old_connections()

        thread = threading.Thread(
            target=_worker,
            name=f'superbae-finalize-{registration_pk}',
            daemon=True,
        )
        thread.start()
        return True
