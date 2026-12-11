import hashlib
import hmac
import json
import shutil
import tempfile
import uuid
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from registration_app.models import (
    ParticipantRegistration,
    PaymentTransaction,
    UploadedSubmission,
)
from registration_app.services.google_drive_service import GoogleDriveIntegrationError

User = get_user_model()


class SuperBaeHackathonTests(APITestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp(prefix='sb_test_media_')
        self.media_override = override_settings(
            MEDIA_ROOT=self.temp_media,
            EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
            RAZORPAY_KEY_ID='rzp_test_superbae_key',
            RAZORPAY_KEY_SECRET='rzp_test_superbae_secret',
            RAZORPAY_WEBHOOK_SECRET='rzp_test_webhook_secret',
            RAZORPAY_PAYMENT_LINK='https://rzp.io/rzp/R2TCWsxu',
        )
        self.media_override.enable()

        self.staff_user = User.objects.create_user(
            username='admin_user',
            email='admin@superbae.in',
            password='StrongAdminPassword123!',
            is_staff=True,
        )
        self.normal_user = User.objects.create_user(
            username='participant_user',
            email='user@example.com',
            password='UserPassword123!',
            is_staff=False,
        )

    def tearDown(self):
        self.media_override.disable()
        shutil.rmtree(self.temp_media, ignore_errors=True)

    @staticmethod
    def _sample_file(
        name='concept_art.zip',
        content=b'PK\x03\x04fake-zip-bytes',
        content_type='application/zip',
    ):
        return SimpleUploadedFile(name, content, content_type=content_type)

    @staticmethod
    def _mock_razorpay_client(
        link_id='plink_test_123',
        short_url='https://rzp.io/i/superbae123',
        order_id='order_test_123',
        payment_status='captured',
        amount=9900,
    ):
        mock_client = MagicMock()
        mock_client.payment_link.create.side_effect = lambda data: {
            'id': link_id,
            'short_url': short_url,
            'reference_id': data['reference_id'],
            'order_id': order_id,
            'amount': amount,
            'currency': 'INR',
            'status': 'created',
        }
        mock_client.payment.fetch.return_value = {
            'id': 'pay_test_999',
            'order_id': order_id,
            'status': payment_status,
            'amount': amount,
            'currency': 'INR',
        }
        return mock_client

    @staticmethod
    def _webhook_signature(raw_body: bytes, secret: str = 'rzp_test_webhook_secret') -> str:
        return hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()

    def _create_registration(
        self,
        full_name='Priya Sharma',
        email='priya@example.com',
        category='UI/UX Design',
        portfolio_url='https://github.com/priya',
        link_id='plink_test_123',
        short_url='https://rzp.io/i/superbae123',
        order_id='order_test_123',
    ):
        with patch('registration_app.services.razorpay_service.razorpay.Client') as client_cls:
            client_cls.return_value = self._mock_razorpay_client(
                link_id=link_id,
                short_url=short_url,
                order_id=order_id,
            )
            resp = self.client.post(
                '/api/registrations/',
                data={
                    'full_name': full_name,
                    'category': category,
                    'role': 'Designer',
                    'email': email,
                    'phone': '9876543210',
                    'portfolio_url': portfolio_url,
                    'idempotency_key': str(uuid.uuid4()),
                    'file': self._sample_file(),
                },
                format='multipart',
            )
        return resp

    def test_valid_registration_creates_pending_payment_and_dynamic_link(self):
        resp = self._create_registration(portfolio_url='')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        reg_data = resp.data['registration']
        pay_data = resp.data['payment']
        self.assertIsNone(reg_data['registration_id'])
        self.assertTrue(reg_data['checkout_reference'].startswith('CHK-'))
        self.assertEqual(reg_data['registration_status'], 'PENDING_PAYMENT')
        self.assertEqual(pay_data['payment_amount'], 99)
        self.assertEqual(pay_data['payment_status'], 'PENDING')
        self.assertEqual(pay_data['payment_url'], 'https://rzp.io/i/superbae123')
        self.assertEqual(pay_data['payment_reference_id'], reg_data['checkout_reference'])
        self.assertEqual(pay_data['tracking_mode'], 'DYNAMIC_PAYMENT_LINK')

    @override_settings(RAZORPAY_KEY_ID='', RAZORPAY_KEY_SECRET='')
    def test_static_payment_link_fallback_returns_superbae_team_url(self):
        resp = self.client.post(
            '/api/registrations/',
            data={
                'full_name': 'Aarav Patel',
                'category': 'Graphic Design',
                'role': 'Designer',
                'email': 'aarav@example.com',
                'phone': '9876543219',
                'idempotency_key': str(uuid.uuid4()),
                'file': self._sample_file(),
            },
            format='multipart',
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data['registration']['registration_status'], 'PENDING_PAYMENT')
        self.assertEqual(resp.data['payment']['payment_url'], 'https://rzp.io/rzp/R2TCWsxu')
        self.assertEqual(resp.data['payment']['payment_amount'], 99)
        self.assertEqual(resp.data['payment']['tracking_mode'], 'STATIC_PAYMENT_LINK')

    @override_settings(
        RAZORPAY_FORCE_STATIC_LINK=True,
        RAZORPAY_PAYMENT_LINK='https://rzp.io/rzp/R2TCWsxu',
    )
    def test_force_static_link_overrides_configured_api_credentials(self):
        """With the flag on, the static page is served even though API keys are present."""
        resp = self.client.post(
            '/api/registrations/',
            data={
                'full_name': 'Nikhil Rao',
                'category': 'Graphic Design',
                'role': 'Designer',
                'email': 'nikhil.static@example.com',
                'phone': '9876543218',
                'idempotency_key': str(uuid.uuid4()),
                'file': self._sample_file(),
            },
            format='multipart',
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        payment = resp.data['payment']
        self.assertEqual(payment['payment_url'], 'https://rzp.io/rzp/R2TCWsxu')
        self.assertEqual(payment['tracking_mode'], 'STATIC_PAYMENT_LINK')
        self.assertIn('RAZORPAY_FORCE_STATIC_LINK', payment['configuration_message'])
        # API credentials are still reported as configured; only link creation is bypassed.
        self.assertTrue(payment['razorpay_configured'])

    def test_missing_required_fields_and_invalid_inputs_rejected(self):
        missing = self.client.post('/api/registrations/', data={'full_name': 'Priya'}, format='multipart')
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)

        bad_email = self.client.post(
            '/api/registrations/',
            data={
                'full_name': 'Priya Sharma',
                'category': 'UI/UX Design',
                'role': 'Designer',
                'email': 'not-an-email',
                'phone': '9876543210',
                'file': self._sample_file(),
            },
            format='multipart',
        )
        self.assertEqual(bad_email.status_code, status.HTTP_400_BAD_REQUEST)

        bad_non_zip = self.client.post(
            '/api/registrations/',
            data={
                'full_name': 'Priya Sharma',
                'category': 'UI/UX Design',
                'role': 'Designer',
                'email': 'priya@example.com',
                'phone': '9876543210',
                'file': self._sample_file(name='concept_art.png', content=b'\x89PNG\r\n\x1a\nfake', content_type='image/png'),
            },
            format='multipart',
        )
        self.assertEqual(bad_non_zip.status_code, status.HTTP_400_BAD_REQUEST)

        bad_ext = self.client.post(
            '/api/registrations/',
            data={
                'full_name': 'Priya Sharma',
                'category': 'UI/UX Design',
                'role': 'Designer',
                'email': 'priya@example.com',
                'phone': '9876543210',
                'file': self._sample_file(name='malware.exe', content=b'MZ...', content_type='application/x-msdownload'),
            },
            format='multipart',
        )
        self.assertEqual(bad_ext.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(MAX_UPLOAD_SIZE_BYTES=100, MAX_UPLOAD_SIZE_MB=0)
    def test_oversized_file_rejected(self):
        resp = self.client.post(
            '/api/registrations/',
            data={
                'full_name': 'Priya Sharma',
                'category': 'UI/UX Design',
                'role': 'Designer',
                'email': 'priya@example.com',
                'phone': '9876543210',
                'file': self._sample_file(content=b'x' * 250),
            },
            format='multipart',
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('registration_app.services.registration_workflow.GoogleDriveService')
    def test_payment_link_paid_webhook_confirms_registration_and_sends_email_once(self, mock_drive_cls):
        def fake_upload(registration, submission):
            registration.google_drive_folder_id = 'drv_folder_pl'
            registration.google_drive_folder_url = 'https://drive.google.com/drive/folders/drv_folder_pl'
            registration.save()
            submission.google_drive_file_id = 'drv_file_pl'
            submission.google_drive_file_url = 'https://drive.google.com/file/d/drv_file_pl/view'
            submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
            submission.save()
            return submission

        mock_drive_cls.return_value.upload_submission_file.side_effect = fake_upload

        create_resp = self._create_registration(link_id='plink_paid_1', order_id='order_paid_1')
        self.assertIsNone(create_resp.data['registration']['registration_id'])
        chk_ref = create_resp.data['registration']['checkout_reference']

        payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_paid_1',
                        'amount': 9900,
                        'amount_paid': 9900,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': chk_ref,
                        'notes': {'checkout_reference': chk_ref},
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_plink_1',
                        'order_id': 'order_paid_1',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw = json.dumps(payload).encode('utf-8')
        sig = self._webhook_signature(raw)

        resp1 = self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=sig,
            HTTP_X_RAZORPAY_EVENT_ID='evt_plink_1',
        )
        # Duplicate webhook retry
        resp2 = self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=sig,
            HTTP_X_RAZORPAY_EVENT_ID='evt_plink_1',
        )

        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(resp2.data['status'], 'duplicate_ignored')
        self.assertEqual(mock_drive_cls.return_value.upload_submission_file.call_count, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, 'SuperBae Creative Hackathon - Registration Confirmed')

        reg = ParticipantRegistration.objects.get(checkout_reference=chk_ref)
        self.assertIsNotNone(reg.registration_id)
        self.assertTrue(reg.registration_id.startswith('SBH2026'))
        self.assertIn(reg.registration_id, mail.outbox[0].body)
        self.assertEqual(reg.registration_status, ParticipantRegistration.STATUS_CONFIRMED)
        self.assertTrue(reg.confirmation_email_sent)
        txn = reg.payments.get(razorpay_payment_id='pay_plink_1')
        self.assertEqual(txn.payment_status, PaymentTransaction.STATUS_CAPTURED)
        self.assertEqual(txn.payment_reference_id, chk_ref)

    def test_invalid_webhook_signature_rejected(self):
        payload = {'event': 'payment_link.paid', 'payload': {}}
        raw = json.dumps(payload).encode('utf-8')
        resp = self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE='wrong-signature',
        )
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_wrong_payment_amount_rejected(self):
        create_resp = self._create_registration(link_id='plink_amt_1', order_id='order_amt_1')
        chk_ref = create_resp.data['registration']['checkout_reference']

        payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_amt_1',
                        'amount': 5000,
                        'amount_paid': 5000,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': chk_ref,
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_wrong_amt',
                        'order_id': 'order_amt_1',
                        'amount': 5000,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw = json.dumps(payload).encode('utf-8')
        resp = self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw),
            HTTP_X_RAZORPAY_EVENT_ID='evt_wrong_amt',
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        reg = ParticipantRegistration.objects.get(checkout_reference=chk_ref)
        self.assertIsNone(reg.registration_id)
        self.assertEqual(reg.registration_status, ParticipantRegistration.STATUS_PENDING_PAYMENT)
        self.assertEqual(len(mail.outbox), 0)

    def test_payment_failed_webhook_keeps_unconfirmed_and_allows_retry(self):
        create_resp = self._create_registration(link_id='plink_fail_1', order_id='order_fail_1')
        chk_ref = create_resp.data['registration']['checkout_reference']

        payload = {
            'event': 'payment.failed',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_failed_1',
                        'order_id': 'order_fail_1',
                        'payment_link_id': 'plink_fail_1',
                        'status': 'failed',
                        'error_description': 'Bank declined',
                    }
                }
            },
        }
        raw = json.dumps(payload).encode('utf-8')
        resp = self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw),
            HTTP_X_RAZORPAY_EVENT_ID='evt_fail_1',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        reg = ParticipantRegistration.objects.get(checkout_reference=chk_ref)
        self.assertIsNone(reg.registration_id)
        self.assertEqual(reg.registration_status, ParticipantRegistration.STATUS_PAYMENT_FAILED)
        self.assertEqual(len(mail.outbox), 0)

        # Retry payment safely
        with patch('registration_app.services.razorpay_service.razorpay.Client') as client_cls:
            client_cls.return_value = self._mock_razorpay_client(
                link_id='plink_retry_2',
                short_url='https://rzp.io/i/retry2',
            )
            retry_resp = self.client.post(f'/api/registrations/{chk_ref}/initiate-payment/')
        self.assertEqual(retry_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(retry_resp.data['payment']['payment_url'], 'https://rzp.io/i/retry2')

    @patch('registration_app.services.registration_workflow.GoogleDriveService')
    def test_one_participants_payment_cannot_confirm_another_registration(self, mock_drive_cls):
        def fake_upload(registration, submission):
            registration.google_drive_folder_id = 'drv_1'
            registration.google_drive_folder_url = 'https://drive.google.com/drive/folders/drv_1'
            registration.save()
            submission.google_drive_file_id = 'drv_f_1'
            submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
            submission.save()
            return submission

        mock_drive_cls.return_value.upload_submission_file.side_effect = fake_upload

        r1 = self._create_registration(
            full_name='Alice',
            email='alice@example.com',
            link_id='plink_alice',
            order_id='order_alice',
        ).data['registration']['checkout_reference']
        r2 = self._create_registration(
            full_name='Bob',
            email='bob@example.com',
            link_id='plink_bob',
            order_id='order_bob',
        ).data['registration']['checkout_reference']

        # 1. Conflicting reference_id vs link_id is rejected
        conflict_payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_alice',
                        'amount': 9900,
                        'amount_paid': 9900,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': r2,  # Mismatch!
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_conflict_1',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw_conflict = json.dumps(conflict_payload).encode('utf-8')
        conflict_resp = self.client.post(
            '/api/payments/webhook/',
            data=raw_conflict,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw_conflict),
            HTTP_X_RAZORPAY_EVENT_ID='evt_conflict_1',
        )
        self.assertEqual(conflict_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # 2. Email-only webhook without registration/link/order reference does NOT confirm either registration
        email_only_payload = {
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_email_only',
                        'email': 'bob@example.com',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                }
            },
        }
        raw_email_only = json.dumps(email_only_payload).encode('utf-8')
        email_only_resp = self.client.post(
            '/api/payments/webhook/',
            data=raw_email_only,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw_email_only),
            HTTP_X_RAZORPAY_EVENT_ID='evt_email_only',
        )
        self.assertEqual(email_only_resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(email_only_resp.data['status'], 'unmatched_registration')
        self.assertEqual(
            ParticipantRegistration.objects.get(checkout_reference=r2).registration_status,
            ParticipantRegistration.STATUS_PENDING_PAYMENT,
        )

        # 3. Legitimate payment for Alice confirms Alice, and reusing same payment ID for Bob returns 409
        ok_payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_alice',
                        'amount': 9900,
                        'amount_paid': 9900,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': r1,
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_shared_attempt',
                        'order_id': 'order_alice',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw_ok = json.dumps(ok_payload).encode('utf-8')
        self.assertEqual(
            self.client.post(
                '/api/payments/webhook/',
                data=raw_ok,
                content_type='application/json',
                HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw_ok),
                HTTP_X_RAZORPAY_EVENT_ID='evt_alice_ok',
            ).status_code,
            status.HTTP_200_OK,
        )

        reuse_payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_bob',
                        'amount': 9900,
                        'amount_paid': 9900,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': r2,
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_shared_attempt',  # Same payment ID!
                        'order_id': 'order_bob',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw_reuse = json.dumps(reuse_payload).encode('utf-8')
        reuse_resp = self.client.post(
            '/api/payments/webhook/',
            data=raw_reuse,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw_reuse),
            HTTP_X_RAZORPAY_EVENT_ID='evt_bob_reuse',
        )
        self.assertEqual(reuse_resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(
            ParticipantRegistration.objects.get(checkout_reference=r2).registration_status,
            ParticipantRegistration.STATUS_PENDING_PAYMENT,
        )

    @patch('registration_app.services.registration_workflow.GoogleDriveService')
    def test_google_drive_failure_blocks_confirmation_until_retry(self, mock_drive_cls):
        mock_drive_cls.return_value.upload_submission_file.side_effect = GoogleDriveIntegrationError('Drive error')
        chk_ref = self._create_registration(link_id='plink_drv', order_id='order_drv').data['registration'][
            'checkout_reference'
        ]

        payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_drv',
                        'amount': 9900,
                        'amount_paid': 9900,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': chk_ref,
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_drv_1',
                        'order_id': 'order_drv',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw = json.dumps(payload).encode('utf-8')
        self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw),
            HTTP_X_RAZORPAY_EVENT_ID='evt_drv_1',
        )

        reg = ParticipantRegistration.objects.get(checkout_reference=chk_ref)
        self.assertIsNone(reg.registration_id)
        self.assertEqual(reg.registration_status, ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING)
        self.assertEqual(len(mail.outbox), 0)

        def recover(registration, submission):
            registration.google_drive_folder_id = 'drv_ok'
            registration.google_drive_folder_url = 'https://drive.google.com/drive/folders/drv_ok'
            registration.save()
            submission.google_drive_file_id = 'drv_file_ok'
            submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
            submission.save()
            return submission

        mock_drive_cls.return_value.upload_submission_file.side_effect = recover
        reg_pending_drv = ParticipantRegistration.objects.get(checkout_reference=chk_ref)
        self.assertIsNone(reg_pending_drv.registration_id)
        self.assertEqual(reg_pending_drv.registration_status, ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING)

        self.client.force_authenticate(user=self.staff_user)
        retry_resp = self.client.post(f'/api/admin/registrations/{chk_ref}/retry-drive-upload/')
        self.assertEqual(retry_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(retry_resp.data['workflow']['confirmed'])
        self.assertTrue(retry_resp.data['registration']['registration_id'].startswith('SBH2026'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(retry_resp.data['registration']['registration_id'], mail.outbox[0].body)

    @patch('registration_app.services.registration_workflow.GoogleDriveService')
    def test_admin_access_and_csv_excel_export_include_payment_reference(self, mock_drive_cls):
        def fake_upload(registration, submission):
            registration.google_drive_folder_id = 'drv_admin_1'
            registration.google_drive_folder_url = 'https://drive.google.com/drive/folders/drv_admin_1'
            registration.save()
            submission.google_drive_file_id = 'drv_admin_f1'
            submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
            submission.save()
            return submission

        mock_drive_cls.return_value.upload_submission_file.side_effect = fake_upload

        # Create one abandoned unpaid attempt and one successfully paid + confirmed registration
        unpaid_chk = self._create_registration(
            full_name='Abandoned User',
            email='unpaid@example.com',
            link_id='plink_unpaid_admin',
            order_id='order_unpaid_admin',
        ).data['registration']['checkout_reference']
        chk_ref = self._create_registration(
            full_name='Rahul Verma',
            email='rahul@example.com',
            link_id='plink_paid_admin',
            order_id='order_paid_admin',
        ).data['registration']['checkout_reference']

        payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_paid_admin',
                        'amount': 9900,
                        'amount_paid': 9900,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': chk_ref,
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_paid_admin',
                        'order_id': 'order_paid_admin',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw = json.dumps(payload).encode('utf-8')
        self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw),
            HTTP_X_RAZORPAY_EVENT_ID='evt_paid_admin',
        )

        self.assertEqual(self.client.get('/api/admin/registrations/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(user=self.normal_user)
        self.assertEqual(self.client.get('/api/admin/dashboard/').status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.staff_user)
        stats_resp = self.client.get('/api/admin/dashboard/')
        self.assertEqual(stats_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(stats_resp.data['total_registrations'], 1)
        self.assertEqual(stats_resp.data['confirmed_registrations'], 1)

        list_resp = self.client.get('/api/admin/registrations/')
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(list_resp.data['count'], 1)
        self.assertTrue(list_resp.data['results'][0]['registration_id'].startswith('SBH2026'))
        self.assertEqual(list_resp.data['results'][0]['payment_reference_id'], chk_ref)

        csv_resp = self.client.get('/api/admin/export/?file_type=csv')
        self.assertEqual(csv_resp.status_code, status.HTTP_200_OK)
        csv_text = csv_resp.content.decode('utf-8')
        self.assertIn('Payment Reference ID', csv_text)
        self.assertIn(chk_ref, csv_text)
        self.assertNotIn(unpaid_chk, csv_text)

        # Explicit filter still allows inspecting pending payment attempts if needed
        pending_resp = self.client.get('/api/admin/registrations/?registration_status=PENDING_PAYMENT')
        self.assertEqual(pending_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(pending_resp.data['count'], 1)
        self.assertEqual(pending_resp.data['results'][0]['checkout_reference'], unpaid_chk)

        xlsx_resp = self.client.get('/api/admin/export/?file_type=xlsx')
        self.assertEqual(xlsx_resp.status_code, status.HTTP_200_OK)
        self.assertIn('spreadsheetml.sheet', xlsx_resp['Content-Type'])

    @patch('registration_app.services.registration_workflow.GoogleDriveService')
    def test_multiple_files_stored_in_single_participant_drive_folder(self, mock_drive_cls):
        uploaded_names = []

        def fake_upload(registration, submission):
            registration.google_drive_folder_id = 'drv_multi_folder'
            registration.google_drive_folder_url = 'https://drive.google.com/drive/folders/drv_multi_folder'
            registration.save()
            uploaded_names.append((registration.drive_folder_name, submission.original_file_name))
            submission.google_drive_file_id = f'drv_file_{submission.id}'
            submission.google_drive_file_url = f'https://drive.google.com/file/d/drv_file_{submission.id}/view'
            submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
            submission.save()
            return submission

        mock_drive_cls.return_value.upload_submission_file.side_effect = fake_upload

        with patch('registration_app.services.razorpay_service.razorpay.Client') as client_cls:
            client_cls.return_value = self._mock_razorpay_client(
                link_id='plink_multi_1',
                order_id='order_multi_1',
            )
            resp = self.client.post(
                '/api/registrations/',
                data={
                    'full_name': 'Priya Sharma',
                    'category': 'UI/UX Design',
                    'role': 'Designer',
                    'email': 'priya.multi@example.com',
                    'phone': '9876543210',
                    'idempotency_key': str(uuid.uuid4()),
                    'files': [
                        self._sample_file(name='wireframe.zip'),
                        self._sample_file(name='case_study.zip'),
                    ],
                },
                format='multipart',
            )

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        chk_ref = resp.data['registration']['checkout_reference']

        payload = {
            'event': 'payment_link.paid',
            'payload': {
                'payment_link': {
                    'entity': {
                        'id': 'plink_multi_1',
                        'amount': 9900,
                        'amount_paid': 9900,
                        'currency': 'INR',
                        'status': 'paid',
                        'reference_id': chk_ref,
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_multi_1',
                        'order_id': 'order_multi_1',
                        'amount': 9900,
                        'currency': 'INR',
                        'status': 'captured',
                    }
                },
            },
        }
        raw = json.dumps(payload).encode('utf-8')
        wh_resp = self.client.post(
            '/api/payments/webhook/',
            data=raw,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=self._webhook_signature(raw),
            HTTP_X_RAZORPAY_EVENT_ID='evt_multi_1',
        )
        self.assertEqual(wh_resp.status_code, status.HTTP_200_OK)

        reg = ParticipantRegistration.objects.get(checkout_reference=chk_ref)
        self.assertIsNotNone(reg.registration_id)
        self.assertTrue(reg.registration_id.startswith('SBH2026'))
        self.assertEqual(reg.registration_status, ParticipantRegistration.STATUS_CONFIRMED)
        self.assertEqual(reg.google_drive_folder_url, 'https://drive.google.com/drive/folders/drv_multi_folder')
        self.assertEqual(
            uploaded_names,
            [
                # Folder naming is Name_Category_Phone: participants share first names, so the
                # number is what tells two of them apart when browsing Drive. Both files land
                # in the same folder, which is what repeat uploads from one link must do.
                ('Priya Sharma_UI UX Design_+919876543210', 'wireframe.zip'),
                ('Priya Sharma_UI UX Design_+919876543210', 'case_study.zip'),
            ],
        )

    @patch('registration_app.services.registration_workflow.GoogleDriveService')
    @patch('registration_app.services.razorpay_service.razorpay.Client')
    def test_status_endpoint_verifies_paid_link_via_razorpay_api_without_webhook(
        self, mock_client_cls, mock_drive_cls
    ):
        mock_client = self._mock_razorpay_client(link_id='plink_api_sync_1', order_id='order_api_1')
        mock_client_cls.return_value = mock_client

        def fake_upload(registration, submission):
            registration.google_drive_folder_id = 'drv_sync_1'
            registration.google_drive_folder_url = 'https://drive.google.com/drive/folders/drv_sync_1'
            registration.save()
            submission.google_drive_file_id = 'drv_file_sync_1'
            submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
            submission.save()
            return submission

        mock_drive_cls.return_value.upload_submission_file.side_effect = fake_upload

        create_resp = self.client.post(
            '/api/registrations/',
            data={
                'full_name': 'Karthik R',
                'category': 'Graphic Design',
                'role': 'Designer',
                'email': 'karthik@example.com',
                'phone': '9876543215',
                'idempotency_key': str(uuid.uuid4()),
                'file': self._sample_file(name='poster.zip'),
            },
            format='multipart',
        )
        self.assertIsNone(create_resp.data['registration']['registration_id'])
        chk_ref = create_resp.data['registration']['checkout_reference']

        # 1. While still unpaid ('created'), status remains PENDING_PAYMENT & no registration_id yet
        mock_client.payment_link.fetch.return_value = {
            'id': 'plink_api_sync_1',
            'status': 'created',
            'amount_paid': 0,
            'currency': 'INR',
            'reference_id': chk_ref,
            'payments': [],
        }
        unpaid_resp = self.client.get(f'/api/registrations/{chk_ref}/status/')
        self.assertEqual(unpaid_resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(unpaid_resp.data['registration_id'])
        self.assertIsNone(unpaid_resp.data['whatsapp_group_url'])
        self.assertEqual(unpaid_resp.data['registration_status'], 'PENDING_PAYMENT')
        self.assertEqual(len(mail.outbox), 0)

        # 2. Once Razorpay API reports 'paid' & 'captured' 9900 paise, status endpoint confirms & assigns SBH2026XXXX!
        mock_client.payment_link.fetch.return_value = {
            'id': 'plink_api_sync_1',
            'status': 'paid',
            'amount_paid': 9900,
            'currency': 'INR',
            'reference_id': chk_ref,
            'order_id': 'order_api_1',
            'payments': [
                {
                    'payment_id': 'pay_api_sync_99',
                    'amount': 9900,
                    'currency': 'INR',
                    'status': 'captured',
                }
            ],
        }
        paid_resp = self.client.get(f'/api/registrations/{chk_ref}/status/')
        self.assertEqual(paid_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(paid_resp.data['registration_status'], 'CONFIRMED')
        self.assertIsNotNone(paid_resp.data['registration_id'])
        self.assertTrue(paid_resp.data['registration_id'].startswith('SBH2026'))
        self.assertIn('chat.whatsapp.com/GG06UOdGktZEJAY1vS9qHe', paid_resp.data['whatsapp_group_url'])
        self.assertEqual(paid_resp.data['latest_payment']['payment_status'], 'CAPTURED')
        self.assertEqual(paid_resp.data['latest_payment']['razorpay_payment_id'], 'pay_api_sync_99')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(paid_resp.data['registration_id'], mail.outbox[0].body)
        self.assertIn('chat.whatsapp.com/GG06UOdGktZEJAY1vS9qHe', mail.outbox[0].body)
        self.assertIn('chat.whatsapp.com/GG06UOdGktZEJAY1vS9qHe', mail.outbox[0].alternatives[0][0])

        # Also confirm participant can look up status using the newly assigned SBH2026XXXX ID
        by_id_resp = self.client.get(f"/api/registrations/{paid_resp.data['registration_id']}/status/")
        self.assertEqual(by_id_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(by_id_resp.data['registration_id'], paid_resp.data['registration_id'])

    @patch('registration_app.services.registration_workflow.RegistrationWorkflowService.trigger_async_drive_and_finalize')
    @patch('registration_app.services.razorpay_service.razorpay.Client')
    def test_status_endpoint_async_mode_verifies_payment_immediately_and_queues_drive(
        self, mock_client_cls, mock_trigger_async
    ):
        mock_client = self._mock_razorpay_client(link_id='plink_async_1', order_id='order_async_1')
        mock_client_cls.return_value = mock_client

        create_resp = self._create_registration(
            email='async.user@example.com',
            link_id='plink_async_1',
            order_id='order_async_1',
        )
        chk_ref = create_resp.data['registration']['checkout_reference']

        mock_client.payment_link.fetch.return_value = {
            'id': 'plink_async_1',
            'status': 'paid',
            'amount_paid': 9900,
            'currency': 'INR',
            'reference_id': chk_ref,
            'order_id': 'order_async_1',
            'payments': [
                {
                    'payment_id': 'pay_async_99',
                    'amount': 9900,
                    'currency': 'INR',
                    'status': 'captured',
                }
            ],
        }

        with self.captureOnCommitCallbacks(execute=True):
            async_resp = self.client.get(f'/api/registrations/{chk_ref}/status/?async=1')

        self.assertEqual(async_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(
            async_resp.data['registration_status'],
            ParticipantRegistration.STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING,
        )
        self.assertIsNone(async_resp.data['registration_id'])
        self.assertEqual(async_resp.data['latest_payment']['payment_status'], 'CAPTURED')
        self.assertTrue(mock_trigger_async.called)
