import html
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import strip_tags

from registration_app.briefs import brief_for
from registration_app.models import ParticipantRegistration

logger = logging.getLogger(__name__)


class EmailService:
    """
    Sends branded confirmation emails only after verified payment and Drive upload completion.
    Guarantees idempotency via registration.confirmation_email_sent.
    """

    SUBJECT = 'SuperBae Creative Hackathon - Registration Confirmed'

    @classmethod
    def submission_upload_url(cls, registration) -> str:
        """Where the participant is sent to hand in their work.

        By default this is our own upload page, which asks for nothing but the file: no Google
        account, no sign-in, and no sight of anyone else's entry. A Drive folder link cannot do
        that - shared read-only nobody can upload, shared for editing everybody can delete
        everybody else's work - which is why the folder link was replaced.

        HACKATHON_SUBMISSION_UPLOAD_URL still overrides it, so a Google Form can be dropped in
        without a code change. Blank URL and no reference means the email shows no upload section.
        """
        override = getattr(settings, 'HACKATHON_SUBMISSION_UPLOAD_URL', '').strip()
        if override:
            return override
        reference = registration.checkout_reference or registration.registration_id
        if not reference:
            return ''
        base = getattr(settings, 'FRONTEND_BASE_URL', '').rstrip('/')
        return f'{base}/upload/{reference}'

    @classmethod
    def send_registration_confirmation(cls, registration: ParticipantRegistration) -> bool:
        if registration.registration_status != ParticipantRegistration.STATUS_CONFIRMED:
            logger.warning(
                'Refusing to send confirmation email for %s because status is %s (must be CONFIRMED).',
                registration.registration_id,
                registration.registration_status,
            )
            return False

        if registration.confirmation_email_sent:
            logger.info(
                'Confirmation email already sent for %s; skipping duplicate send.',
                registration.registration_id,
            )
            return True

        latest_payment = registration.payments.filter(
            payment_status='CAPTURED'
        ).order_by('-verified_at', '-created_at').first()

        context = {
            'event_name': settings.HACKATHON_EVENT_NAME,
            'participant_name': registration.full_name,
            'registration_id': registration.registration_id,
            'category': registration.category,
            'role': registration.role,
            'fee_inr': settings.HACKATHON_FEE_INR,
            'payment_status': 'Successful',
            'razorpay_payment_id': latest_payment.razorpay_payment_id if latest_payment else 'Verified',
            'drive_folder_url': registration.google_drive_folder_url,
            'cash_prize_inr': settings.HACKATHON_CASH_PRIZE_INR,
            'whatsapp_group_url': getattr(settings, 'WHATSAPP_GROUP_INVITE_URL', ''),
            'submission_upload_url': cls.submission_upload_url(registration),
            # What the participant actually has to make. Empty for a category whose
            # brief has not been written yet, and the template leaves the block out.
            'brief': brief_for(registration.category),
        }

        html_body = render_to_string('emails/registration_confirmation.html', context)
        # strip_tags removes tags but not HTML entities, so the plain-text part showed "&#8377;99"
        # instead of "₹99" and turned the WhatsApp link's "&" into "&amp;", breaking it when copied.
        text_body = html.unescape(strip_tags(html_body))

        try:
            msg = EmailMultiAlternatives(
                subject=cls.SUBJECT,
                body=text_body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[registration.email],
            )
            msg.attach_alternative(html_body, 'text/html')
            msg.send(fail_silently=False)

            registration.confirmation_email_sent = True
            registration.confirmation_email_sent_at = timezone.now()
            registration.last_email_error = ''
            registration.save(
                update_fields=[
                    'confirmation_email_sent',
                    'confirmation_email_sent_at',
                    'last_email_error',
                    'updated_at',
                ]
            )
            logger.info('Sent confirmation email to %s for %s', registration.email, registration.registration_id)
            return True
        except Exception as exc:
            registration.last_email_error = str(exc)
            registration.save(update_fields=['last_email_error', 'updated_at'])
            logger.exception(
                'Failed to send confirmation email for %s: %s',
                registration.registration_id,
                exc,
            )
            return False
