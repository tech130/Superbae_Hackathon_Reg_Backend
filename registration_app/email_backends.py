"""
Email backends that send over HTTPS instead of SMTP.

Render blocks outbound traffic to SMTP ports (25, 465, 587) on free web services, so
Django's smtp.EmailBackend times out there no matter how correct the Gmail credentials
are. Port 443 is not blocked, so an HTTP email API works on the same instance.

Select one with EMAIL_BACKEND, e.g.

    EMAIL_BACKEND=registration_app.email_backends.BrevoAPIBackend
    BREVO_API_KEY=xkeysib-...

Everything else (templates, EmailMultiAlternatives, the resend action) is unchanged:
these are ordinary Django backends, so `msg.send()` keeps working as before.
"""

import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

BREVO_ENDPOINT = 'https://api.brevo.com/v3/smtp/email'
REQUEST_TIMEOUT_SECONDS = 20


class BrevoAPIBackend(BaseEmailBackend):
    """Sends each message through Brevo's transactional email API over HTTPS."""

    def __init__(self, fail_silently: bool = False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = getattr(settings, 'BREVO_API_KEY', '').strip()
        self.endpoint = getattr(settings, 'BREVO_API_URL', BREVO_ENDPOINT).strip() or BREVO_ENDPOINT

    @staticmethod
    def _recipients(addresses) -> list[dict]:
        people = []
        for address in addresses or []:
            name, email = parseaddr(address)
            if not email:
                continue
            person = {'email': email}
            if name:
                person['name'] = name
            people.append(person)
        return people

    def _payload(self, message) -> dict:
        sender_name, sender_email = parseaddr(message.from_email or settings.DEFAULT_FROM_EMAIL)
        sender = {'email': sender_email}
        if sender_name:
            sender['name'] = sender_name

        payload = {
            'sender': sender,
            'to': self._recipients(message.to),
            'subject': message.subject,
            'textContent': message.body or '',
        }
        if self._recipients(message.cc):
            payload['cc'] = self._recipients(message.cc)
        if self._recipients(message.bcc):
            payload['bcc'] = self._recipients(message.bcc)
        if message.reply_to:
            reply_name, reply_email = parseaddr(message.reply_to[0])
            if reply_email:
                payload['replyTo'] = {'email': reply_email}
                if reply_name:
                    payload['replyTo']['name'] = reply_name

        # EmailMultiAlternatives keeps the HTML part in `alternatives`; without it Brevo
        # would send the plain-text fallback only and the branded template would be lost.
        for content, mimetype in getattr(message, 'alternatives', []) or []:
            if mimetype == 'text/html':
                payload['htmlContent'] = content
                break
        else:
            if getattr(message, 'content_subtype', 'plain') == 'html':
                payload['htmlContent'] = message.body

        return payload

    def send_messages(self, email_messages) -> int:
        if not email_messages:
            return 0
        if not self.api_key:
            message = (
                'BREVO_API_KEY is not configured, so BrevoAPIBackend cannot send mail. '
                'Set it, or switch EMAIL_BACKEND back to django.core.mail.backends.smtp.EmailBackend.'
            )
            if self.fail_silently:
                logger.error(message)
                return 0
            raise RuntimeError(message)

        headers = {
            'api-key': self.api_key,
            'accept': 'application/json',
            'content-type': 'application/json',
        }
        sent = 0
        for message in email_messages:
            payload = self._payload(message)
            if not payload['to']:
                continue
            try:
                response = requests.post(
                    self.endpoint, json=payload, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS
                )
            except requests.RequestException as exc:
                if not self.fail_silently:
                    raise RuntimeError(f'Brevo API request failed: {exc}') from exc
                logger.exception('Brevo API request failed.')
                continue

            if response.status_code in (200, 201, 202):
                sent += 1
                continue

            # Brevo answers failures with a JSON body naming the cause (unverified sender,
            # bad key, quota). Surfacing it is what lets last_email_error be useful.
            detail = response.text[:500]
            error = f'Brevo API returned HTTP {response.status_code}: {detail}'
            if not self.fail_silently:
                raise RuntimeError(error)
            logger.error(error)
        return sent
