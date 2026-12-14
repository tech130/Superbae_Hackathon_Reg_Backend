"""Tests for the backup sheet mirror.

The sheet outlives the database on a host that rebuilds its disk, so these cover the parts
that decide whether a registration survives: the retry, and the record of what happened.

GOOGLE_SHEETS_ID is blanked whenever 'test' is in sys.argv (settings.py), so every test here
sets it explicitly AND patches the Google client. Nothing may touch the real spreadsheet.
"""

from unittest.mock import patch

from django.test import TestCase, override_settings

from registration_app.models import ParticipantRegistration
from registration_app.services import sheet_backup

SHEET_ON = {
    'GOOGLE_SHEETS_ID': 'test-sheet-id',
    'GOOGLE_DRIVE_CREDENTIALS_JSON': '{"type": "service_account"}',
}


def make_registration(**overrides):
    values = {
        'full_name': 'Priya Sharma',
        'email': 'priya@example.com',
        'phone': '+919876543210',
        'category': 'UI/UX Design',
        'role': 'Designer',
    }
    values.update(overrides)
    return ParticipantRegistration.objects.create(**values)


@override_settings(**SHEET_ON)
class SheetBackupRetryTests(TestCase):
    def setUp(self):
        # The module warns once per process; reset it so each test starts from the same place.
        sheet_backup._UNCONFIGURED_WARNED = False
        # Signals mirror on save. Silence that so each test drives send() itself.
        patcher = patch('registration_app.services.sheet_backup.send_async')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.registration = make_registration()

    @patch('registration_app.services.sheet_backup.time.sleep')
    @patch('registration_app.services.sheet_backup._write_row')
    def test_a_write_that_fails_twice_then_succeeds_is_recorded_as_synced(self, write, sleep):
        write.side_effect = [TimeoutError('boom'), TimeoutError('boom'), None]

        self.assertTrue(sheet_backup.send(self.registration))

        self.assertEqual(write.call_count, 3)
        self.registration.refresh_from_db()
        self.assertIsNotNone(self.registration.sheet_synced_at)
        self.assertEqual(self.registration.last_sheet_error, '')

    @patch('registration_app.services.sheet_backup.time.sleep')
    @patch('registration_app.services.sheet_backup._write_row')
    def test_exhausted_retries_record_the_error_without_raising(self, write, sleep):
        write.side_effect = ConnectionError('network is unreachable')

        self.assertFalse(sheet_backup.send(self.registration))

        self.assertEqual(write.call_count, sheet_backup.SEND_ATTEMPTS)
        self.registration.refresh_from_db()
        self.assertIn('network is unreachable', self.registration.last_sheet_error)
        self.assertIsNone(self.registration.sheet_synced_at)

    @patch('registration_app.services.sheet_backup.time.sleep')
    @patch('registration_app.services.sheet_backup._write_row')
    def test_a_later_success_clears_the_recorded_error(self, write, sleep):
        write.side_effect = ConnectionError('down')
        sheet_backup.send(self.registration)
        self.registration.refresh_from_db()
        self.assertNotEqual(self.registration.last_sheet_error, '')

        write.side_effect = None
        self.assertTrue(sheet_backup.send(self.registration))

        self.registration.refresh_from_db()
        self.assertEqual(self.registration.last_sheet_error, '')
        self.assertIsNotNone(self.registration.sheet_synced_at)


class SheetBackupOffTests(TestCase):
    """With no credentials the mirror is off. It must say so once, and never raise."""

    def setUp(self):
        sheet_backup._UNCONFIGURED_WARNED = False

    @override_settings(GOOGLE_SHEETS_ID='', GOOGLE_DRIVE_CREDENTIALS_JSON='',
                       GOOGLE_DRIVE_CREDENTIALS='', GOOGLE_SHEETS_CREDENTIALS='',
                       GOOGLE_SHEETS_CREDENTIALS_JSON='')
    def test_unconfigured_warns_once_and_returns_false(self):
        registration = make_registration(email='off@example.com')

        with self.assertLogs('registration_app.services.sheet_backup', level='WARNING') as logs:
            self.assertFalse(sheet_backup.send(registration))
        self.assertIn('Sheet backup is OFF', logs.output[0])

        # The second call must stay quiet, or every save floods the log.
        with patch.object(sheet_backup.logger, 'warning') as warning:
            self.assertFalse(sheet_backup.send(registration))
        warning.assert_not_called()


@override_settings(**SHEET_ON)
class ConfirmationSurvivesSheetFailureTests(TestCase):
    """A registration must still confirm when the spreadsheet is unreachable."""

    def setUp(self):
        sheet_backup._UNCONFIGURED_WARNED = False

    @patch('registration_app.services.sheet_backup.time.sleep')
    @patch('registration_app.services.sheet_backup._write_row')
    def test_send_never_raises_into_its_caller(self, write, sleep):
        write.side_effect = RuntimeError('google is down')
        registration = make_registration(email='resilient@example.com')

        # No assertRaises: the point is that this call simply returns.
        self.assertFalse(sheet_backup.send(registration))
        registration.refresh_from_db()
        self.assertIn('google is down', registration.last_sheet_error)


@override_settings(**SHEET_ON)
class RestoreFromSheetTests(TestCase):
    """A paid participant's upload link must survive the database being rebuilt."""

    SHEET_ROW = {
        'full_name': 'Tech Team',
        'email': 'tech@example.com',
        'phone': '+917677667676',
        'category': 'UI/UX Design',
        'role': 'Freelancer',
        'portfolio_url': 'https://example.com/work',
        'payment_status': 'Paid',
        'amount': '1.00',
        'razorpay_payment_id': 'pay_restored_1',
        'razorpay_order_id': 'order_restored_1',
        'registration_status': 'CONFIRMED',
        'key': 'SBH20260001',
        'checkout_reference': 'CHK-FBECDF251D',
        'drive_folder_url': '',
    }

    def setUp(self):
        sheet_backup._UNCONFIGURED_WARNED = False
        patcher = patch('registration_app.services.sheet_backup.send_async')
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch('registration_app.services.sheet_backup.find_row')
    def test_a_paid_row_is_rebuilt_with_its_payment(self, find_row):
        from registration_app.services import sheet_restore

        find_row.return_value = dict(self.SHEET_ROW)
        restored = sheet_restore.restore('CHK-FBECDF251D')

        self.assertIsNotNone(restored)
        self.assertEqual(restored.full_name, 'Tech Team')
        self.assertEqual(restored.phone, '+917677667676')
        self.assertEqual(restored.registration_id, 'SBH20260001')
        # Without a captured payment the upload would not reach Drive.
        self.assertTrue(restored.has_captured_payment())

    @patch('registration_app.services.sheet_backup.find_row')
    def test_an_unpaid_row_is_rebuilt_without_a_payment(self, find_row):
        from registration_app.services import sheet_restore

        row = dict(self.SHEET_ROW, payment_status='Pending')
        find_row.return_value = row
        restored = sheet_restore.restore('CHK-FBECDF251D')

        self.assertIsNotNone(restored)
        self.assertFalse(restored.has_captured_payment())

    @patch('registration_app.services.sheet_backup.find_row')
    def test_a_reference_the_sheet_does_not_know_restores_nothing(self, find_row):
        from registration_app.services import sheet_restore

        find_row.return_value = {}
        self.assertIsNone(sheet_restore.restore('CHK-NEVEREXISTED'))
        self.assertEqual(ParticipantRegistration.objects.count(), 0)

    @patch('registration_app.services.sheet_backup.find_row')
    def test_restoring_twice_does_not_duplicate(self, find_row):
        from registration_app.services import sheet_restore

        find_row.return_value = dict(self.SHEET_ROW)
        first = sheet_restore.restore('CHK-FBECDF251D')
        second = sheet_restore.restore('CHK-FBECDF251D')

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(ParticipantRegistration.objects.count(), 1)
        self.assertEqual(first.payments.count(), 1)

    @patch('registration_app.services.sheet_backup.find_row')
    def test_the_official_id_is_dropped_when_somebody_else_holds_it(self, find_row):
        """The counter restarts from 1 after a rebuild, so the ID can already be taken."""
        from registration_app.services import sheet_restore

        make_registration(email='other@example.com', registration_id='SBH20260001')
        find_row.return_value = dict(self.SHEET_ROW)

        restored = sheet_restore.restore('CHK-FBECDF251D')

        self.assertIsNotNone(restored)
        self.assertIsNone(restored.registration_id)
        self.assertEqual(restored.checkout_reference, 'CHK-FBECDF251D')


@override_settings(**SHEET_ON)
class UploadLinkRecoveryTests(TestCase):
    """The endpoint behind the emailed link must find a restored registration."""

    def setUp(self):
        sheet_backup._UNCONFIGURED_WARNED = False
        patcher = patch('registration_app.services.sheet_backup.send_async')
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch('registration_app.services.sheet_backup.find_row')
    def test_status_endpoint_recovers_a_wiped_registration(self, find_row):
        find_row.return_value = dict(RestoreFromSheetTests.SHEET_ROW)

        response = self.client.get('/api/registrations/CHK-FBECDF251D/status/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['full_name'], 'Tech Team')

    @patch('registration_app.services.sheet_backup.find_row')
    def test_a_reference_in_no_sheet_still_returns_not_found(self, find_row):
        find_row.return_value = {}

        response = self.client.get('/api/registrations/CHK-NOTHING/status/')

        self.assertEqual(response.status_code, 404)


class ConfirmationBriefTests(TestCase):
    """The confirmation email carries the task brief for the category the participant chose."""

    def _render(self, category: str) -> str:
        from django.core import mail
        from registration_app.services.email_service import EmailService

        registration = make_registration(
            category=category,
            email=f'{category.replace("/", "-").replace(" ", "-").lower()}@example.com',
            registration_status=ParticipantRegistration.STATUS_CONFIRMED,
            registration_id=f'SBH2026{abs(hash(category)) % 9000 + 1000}',
        )
        mail.outbox = []
        self.assertTrue(EmailService.send_registration_confirmation(registration))
        return mail.outbox[0].alternatives[0][0]

    def test_a_ui_ux_participant_is_told_the_task_rules_and_coordinator(self):
        html = self._render('UI/UX Design')

        self.assertIn('Design for Everyday Life', html)
        self.assertIn('Digital Wardrobe', html)
        self.assertIn('24/12/2026', html)
        self.assertIn('Sathish Kumar', html)
        self.assertIn('9791311511', html)
        # Every rule has to survive into the email, not just the first.
        self.assertIn('Low-fidelity wireframes are optional', html)
        self.assertIn('creativity and originality', html)

    def test_a_category_without_a_brief_still_gets_its_confirmation(self):
        """Four briefs are unwritten; those participants must not get a broken email."""
        html = self._render('Graphic Design')

        self.assertNotIn('Your challenge', html)
        self.assertNotIn('Coordinator', html)
        # The rest of the confirmation is intact.
        self.assertIn('Graphic Design', html)
        self.assertIn('Registration ID', html)
