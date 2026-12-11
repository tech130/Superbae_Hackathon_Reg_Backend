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
