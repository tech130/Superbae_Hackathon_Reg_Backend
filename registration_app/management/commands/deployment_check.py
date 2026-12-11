"""
Reports what is actually configured on the running host.

Render's dashboard shows the variables that are set, not what they resolve to, so a path
pointing at a file that was never deployed, or an unset DATABASE_URL quietly falling back to
SQLite, both look fine there. Run this in the Render Shell to see the truth:

    python manage.py deployment_check

Pass --send-test-email you@example.com to prove the mail path end to end.
"""

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand
from django.db import connections

OK = 'OK'
WARN = 'WARN'
FAIL = 'FAIL'


class Command(BaseCommand):
    help = 'Report database, email, Google and payment configuration on the running host.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--test-sheet',
            action='store_true',
            help='Authenticate against the backup sheet and read its header row.',
        )
        parser.add_argument(
            '--send-test-email',
            dest='test_email',
            default='',
            help='Address to send a real test message to, proving the mail path works.',
        )

    def handle(self, *args, **options):
        self.failures = 0
        self.stdout.write('')
        self._database()
        self._email()
        self._google()
        self._payments()
        self._urls()
        self.stdout.write('')

        if options['test_sheet']:
            self._test_sheet()

        if options['test_email']:
            self._send_test_email(options['test_email'])

        if self.failures:
            self.stdout.write(self.style.ERROR(f'{self.failures} problem(s) found.'))
        else:
            self.stdout.write(self.style.SUCCESS('No problems found.'))

    # -- reporting helpers -------------------------------------------------

    def _line(self, status: str, label: str, detail: str = ''):
        style = {OK: self.style.SUCCESS, WARN: self.style.WARNING, FAIL: self.style.ERROR}[status]
        if status == FAIL:
            self.failures += 1
        self.stdout.write(f'{style(status.ljust(5))} {label}')
        if detail:
            self.stdout.write(f'      {detail}')

    def _heading(self, text: str):
        self.stdout.write(self.style.MIGRATE_HEADING(f'\n{text}'))

    # -- checks ------------------------------------------------------------

    def _database(self):
        self._heading('Database')
        engine = connections['default'].settings_dict['ENGINE']
        name = str(connections['default'].settings_dict.get('NAME') or '')

        if 'sqlite' in engine:
            self._line(
                FAIL, 'SQLite is in use',
                'The database is a file inside the container, so every deploy and every restart '
                'destroys all registrations. Set DATABASE_URL to a Postgres connection string.',
            )
        else:
            self._line(OK, f'{engine.rsplit(".", 1)[-1]} at {name}')

        try:
            connections['default'].cursor()
            self._line(OK, 'Database connection works')
        except Exception as exc:
            self._line(FAIL, 'Database connection failed', str(exc)[:200])

    def _email(self):
        self._heading('Email')
        backend = settings.EMAIL_BACKEND
        self._line(OK, f'EMAIL_BACKEND = {backend}')

        if backend.endswith('BrevoAPIBackend'):
            if getattr(settings, 'BREVO_API_KEY', ''):
                self._line(OK, 'BREVO_API_KEY is set', 'Mail goes over HTTPS, which hosts do not block.')
            else:
                self._line(FAIL, 'BREVO_API_KEY is empty', 'The Brevo backend cannot send without it.')
        elif 'smtp' in backend:
            if not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD:
                self._line(FAIL, 'EMAIL_HOST_USER or EMAIL_HOST_PASSWORD is empty')
            else:
                self._line(OK, f'SMTP {settings.EMAIL_HOST}:{settings.EMAIL_PORT} as {settings.EMAIL_HOST_USER}')
            self._line(
                WARN, 'SMTP is blocked on some hosts',
                'Render free web services drop outbound traffic to ports 25, 465 and 587. '
                'If sends fail with "Network is unreachable" or time out, switch EMAIL_BACKEND to '
                'registration_app.email_backends.BrevoAPIBackend, or upgrade the instance.',
            )

        self._line(OK, f'DEFAULT_FROM_EMAIL = {settings.DEFAULT_FROM_EMAIL}')

    def _google(self):
        self._heading('Google Drive and Sheets')
        raw = getattr(settings, 'GOOGLE_DRIVE_CREDENTIALS_JSON', '').strip()
        path = getattr(settings, 'GOOGLE_DRIVE_CREDENTIALS', '').strip()

        if raw:
            self._line(OK, 'GOOGLE_DRIVE_CREDENTIALS_JSON is set')
        elif path:
            import os
            if os.path.exists(path):
                self._line(OK, f'GOOGLE_DRIVE_CREDENTIALS file found at {path}')
            else:
                self._line(
                    FAIL, f'GOOGLE_DRIVE_CREDENTIALS points at a missing file: {path}',
                    'The credentials file is gitignored, so it is not deployed. Put the file\'s '
                    'contents in GOOGLE_DRIVE_CREDENTIALS_JSON instead and remove this variable.',
                )
        else:
            self._line(FAIL, 'No Google credentials configured',
                       'Drive uploads and the backup sheet both do nothing.')

        folder = getattr(settings, 'GOOGLE_DRIVE_FOLDER_ID', '')
        self._line(OK if folder else WARN, f'GOOGLE_DRIVE_FOLDER_ID = {folder or "(unset)"}')

        sheet = getattr(settings, 'GOOGLE_SHEETS_ID', '')
        if sheet:
            self._line(OK, f'GOOGLE_SHEETS_ID = {sheet}')
        else:
            self._line(WARN, 'GOOGLE_SHEETS_ID is unset', 'Registrations are not backed up to a sheet.')

        from registration_app.services import sheet_backup
        if sheet_backup.configured():
            self._line(OK, 'Sheet backup is ON', 'Run again with --test-sheet to prove it reaches Google.')
        else:
            self._line(
                FAIL, 'Sheet backup is OFF',
                'Registrations are silently not mirrored. Needs GOOGLE_SHEETS_ID and credentials.',
            )

    def _payments(self):
        self._heading('Payments')
        key = getattr(settings, 'RAZORPAY_KEY_ID', '')
        if not key:
            self._line(FAIL, 'RAZORPAY_KEY_ID is empty')
        else:
            mode = 'LIVE' if key.startswith('rzp_live') else 'TEST'
            self._line(OK, f'Razorpay key is {mode} ({key[:12]}...)')

        fee = settings.HACKATHON_FEE_INR
        if key.startswith('rzp_live') and fee != 99:
            self._line(
                WARN, f'HACKATHON_FEE_INR = {fee} with a LIVE key',
                'Participants are charged this amount for real. Set it to 99 before launch.',
            )
        else:
            self._line(OK, f'HACKATHON_FEE_INR = {fee}')

        if getattr(settings, 'RAZORPAY_FORCE_STATIC_LINK', False):
            self._line(
                WARN, 'RAZORPAY_FORCE_STATIC_LINK is on',
                'Every participant gets the same static page, which carries no per-payment '
                'reference, so payments must be reconciled by hand.',
            )
        if not getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', ''):
            self._line(WARN, 'RAZORPAY_WEBHOOK_SECRET is empty', 'Webhooks cannot be verified.')

    def _urls(self):
        self._heading('URLs')
        backend_url = getattr(settings, 'BACKEND_BASE_URL', '')
        if '127.0.0.1' in backend_url or 'localhost' in backend_url:
            self._line(
                FAIL, f'BACKEND_BASE_URL = {backend_url}',
                'Download links written into the backup sheet point at localhost and are dead '
                'for everyone else. Set it to this service\'s public URL.',
            )
        else:
            self._line(OK, f'BACKEND_BASE_URL = {backend_url}')

        frontend = getattr(settings, 'FRONTEND_BASE_URL', '')
        if '127.0.0.1' in frontend or 'localhost' in frontend:
            self._line(FAIL, f'FRONTEND_BASE_URL = {frontend}',
                       'Upload links in confirmation emails would point at localhost.')
        else:
            self._line(OK, f'FRONTEND_BASE_URL = {frontend}')

        if settings.DEBUG:
            self._line(FAIL, 'DEBUG is True', 'Never run a public site with DEBUG on.')
        if 'replace-in-production' in settings.SECRET_KEY:
            self._line(
                FAIL, 'SECRET_KEY is the development placeholder',
                'It is in the public repository, so submission download links can be forged.',
            )

    def _test_sheet(self):
        self._heading('Reaching the backup sheet')
        from registration_app.services import sheet_backup

        if not sheet_backup.configured():
            self._line(FAIL, 'Not configured, so there is nothing to reach.')
            return
        try:
            service = sheet_backup._service()
            headers = service.spreadsheets().values().get(
                spreadsheetId=sheet_backup._sheet_id(), range='A1:ZZ1',
            ).execute().get('values', [[]])
            names = headers[0] if headers else []
            self._line(OK, f'Read {len(names)} column(s) from the sheet',
                       ', '.join(names[:6]) + ('...' if len(names) > 6 else ''))
        except Exception as exc:
            self._line(FAIL, f'{type(exc).__name__}: {str(exc)[:300]}')

    def _send_test_email(self, address: str):
        self._heading(f'Sending a test message to {address}')
        try:
            msg = EmailMultiAlternatives(
                subject='SuperBae deployment check',
                body='If you are reading this, the mail path on this host works.',
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[address],
            )
            msg.send(fail_silently=False)
            self._line(OK, 'Test message accepted by the mail provider')
        except Exception as exc:
            self._line(FAIL, f'{type(exc).__name__}: {str(exc)[:300]}')
