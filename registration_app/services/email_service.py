import logging
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import strip_tags

from registration_app.models import ParticipantRegistration

logger = logging.getLogger(__name__)


class EmailService:
    """
    Sends branded confirmation emails only after verified payment and Drive upload completion.
    Guarantees idempotency via registration.confirmation_email_sent.
    """

    SUBJECT = 'SuperBae Creative Hackathon - Registration Confirmed'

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
        }

        html_body = render_to_string('emails/registration_confirmation.html', context)
        text_body = strip_tags(html_body)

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
