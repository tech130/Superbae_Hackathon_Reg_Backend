"""Tests for the HTTPS email backend used where SMTP ports are blocked."""

from unittest.mock import patch

from django.core.mail import EmailMultiAlternatives
from django.test import SimpleTestCase, override_settings

from registration_app.email_backends import BrevoAPIBackend

BACKEND = 'registration_app.email_backends.BrevoAPIBackend'


class _FakeResponse:
    def __init__(self, status_code: int, text: str = ''):
        self.status_code = status_code
        self.text = text


def _message() -> EmailMultiAlternatives:
    msg = EmailMultiAlternatives(
        subject='Registration confirmed',
        body='Plain text body',
        from_email='SuperBae Creative Hackathon <support@superbae.co>',
        to=['participant@example.com'],
    )
    msg.attach_alternative('<p>Branded body</p>', 'text/html')
    return msg


@override_settings(EMAIL_BACKEND=BACKEND, BREVO_API_KEY='xkeysib-test-key')
class BrevoAPIBackendTests(SimpleTestCase):
    def test_sends_html_and_text_parts_with_parsed_sender(self):
        with patch('registration_app.email_backends.requests.post') as post:
            post.return_value = _FakeResponse(201)
            sent = BrevoAPIBackend().send_messages([_message()])

        self.assertEqual(sent, 1)
        payload = post.call_args.kwargs['json']
        self.assertEqual(payload['sender'], {
            'email': 'support@superbae.co',
            'name': 'SuperBae Creative Hackathon',
        })
        self.assertEqual(payload['to'], [{'email': 'participant@example.com'}])
        self.assertEqual(payload['subject'], 'Registration confirmed')
        self.assertEqual(payload['textContent'], 'Plain text body')
        # The branded HTML must survive; sending the text part alone would lose the template.
        self.assertEqual(payload['htmlContent'], '<p>Branded body</p>')
        self.assertEqual(post.call_args.kwargs['headers']['api-key'], 'xkeysib-test-key')

    def test_api_error_is_raised_with_the_response_body(self):
        with patch('registration_app.email_backends.requests.post') as post:
            post.return_value = _FakeResponse(401, '{"message":"Key not found"}')
            with self.assertRaises(RuntimeError) as ctx:
                BrevoAPIBackend().send_messages([_message()])

        # last_email_error stores this string, so the cause has to be inside it.
        self.assertIn('401', str(ctx.exception))
        self.assertIn('Key not found', str(ctx.exception))

    def test_api_error_is_swallowed_when_fail_silently(self):
        with patch('registration_app.email_backends.requests.post') as post:
            post.return_value = _FakeResponse(500, 'upstream down')
            sent = BrevoAPIBackend(fail_silently=True).send_messages([_message()])
        self.assertEqual(sent, 0)

    @override_settings(BREVO_API_KEY='')
    def test_missing_api_key_raises_a_named_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            BrevoAPIBackend().send_messages([_message()])
        self.assertIn('BREVO_API_KEY', str(ctx.exception))

    def test_no_messages_makes_no_request(self):
        with patch('registration_app.email_backends.requests.post') as post:
            self.assertEqual(BrevoAPIBackend().send_messages([]), 0)
        post.assert_not_called()


class DeploymentCheckTests(SimpleTestCase):
    """The checks must warn in production and stay quiet in development."""

    def _run(self):
        from registration_app.checks import check_production_configuration
        return {w.id for w in check_production_configuration(None)}

    @override_settings(DEBUG=True)
    def test_development_is_not_warned_about(self):
        self.assertEqual(self._run(), set())

    @override_settings(
        DEBUG=False,
        DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
        SECRET_KEY='dev-superbae-creative-hackathon-secret-key-replace-in-production',
        BACKEND_BASE_URL='http://127.0.0.1:8000',
        FRONTEND_BASE_URL='https://hackathon.superbae.co',
        GOOGLE_SHEETS_ID='',
        GOOGLE_SHEETS_CREDENTIALS='',
        GOOGLE_SHEETS_CREDENTIALS_JSON='',
        GOOGLE_DRIVE_CREDENTIALS='',
        GOOGLE_DRIVE_CREDENTIALS_JSON='',
    )
    def test_production_sqlite_placeholder_key_and_local_url_all_warn(self):
        self.assertEqual(self._run(), {'deployment.W001', 'deployment.W002', 'deployment.W003'})

    @override_settings(
        DEBUG=False,
        DATABASES={'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'superbae'}},
        SECRET_KEY='a-real-random-production-key',
        BACKEND_BASE_URL='https://api.example.com',
        FRONTEND_BASE_URL='https://example.com',
        GOOGLE_SHEETS_ID='',
        GOOGLE_SHEETS_CREDENTIALS='',
        GOOGLE_SHEETS_CREDENTIALS_JSON='',
        GOOGLE_DRIVE_CREDENTIALS='',
        GOOGLE_DRIVE_CREDENTIALS_JSON='',
    )
    def test_a_correct_production_setup_is_silent(self):
        self.assertEqual(self._run(), set())

    @override_settings(
        DEBUG=False,
        DATABASES={'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'superbae'}},
        SECRET_KEY='a-real-random-production-key',
        BACKEND_BASE_URL='https://api.example.com',
        FRONTEND_BASE_URL='https://example.com',
        GOOGLE_SHEETS_ID='a-sheet-id',
        GOOGLE_SHEETS_CREDENTIALS='',
        GOOGLE_SHEETS_CREDENTIALS_JSON='',
        GOOGLE_DRIVE_CREDENTIALS='',
        GOOGLE_DRIVE_CREDENTIALS_JSON='',
    )
    def test_a_sheet_id_without_credentials_warns(self):
        """The exact state production was in: the sheet looks set up but nothing is mirrored."""
        self.assertEqual(self._run(), {'deployment.W004'})

    @override_settings(
        DEBUG=False,
        DATABASES={'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'superbae'}},
        SECRET_KEY='a-real-random-production-key',
        BACKEND_BASE_URL='https://api.example.com',
        FRONTEND_BASE_URL='https://example.com',
        GOOGLE_SHEETS_ID='',
        GOOGLE_SHEETS_CREDENTIALS='',
        GOOGLE_SHEETS_CREDENTIALS_JSON='',
        GOOGLE_DRIVE_CREDENTIALS='',
        GOOGLE_DRIVE_CREDENTIALS_JSON='{"type": "service_account"}',
    )
    def test_credentials_without_a_sheet_id_warns(self):
        self.assertEqual(self._run(), {'deployment.W005'})
