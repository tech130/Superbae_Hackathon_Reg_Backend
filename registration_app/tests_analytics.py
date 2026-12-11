"""Tests for website visitor analytics, per-event registration clicks, and activity logs."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from registration_app.models import ParticipantRegistration, SiteActivityLog

User = get_user_model()


class SiteAnalyticsTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin_user = User.objects.create_user(
            username='analytics_admin',
            email='admin@superbae.co',
            password='StrongPassword!2026',
            is_staff=True,
            is_superuser=True,
        )

    def test_public_site_visit_and_returning_visitor_counts(self):
        # First visit by visitor-1
        resp1 = self.client.post(
            '/api/analytics/track/',
            {'activity_type': 'SITE_VISIT', 'visitor_id': 'vis-1', 'session_id': 'ses-1', 'path': '/'},
            format='json',
        )
        self.assertEqual(resp1.status_code, 201)

        # First visit by visitor-2
        resp2 = self.client.post(
            '/api/analytics/track/',
            {'activity_type': 'SITE_VISIT', 'visitor_id': 'vis-2', 'session_id': 'ses-2', 'path': '/'},
            format='json',
        )
        self.assertEqual(resp2.status_code, 201)

        # Returning visit by visitor-1
        resp3 = self.client.post(
            '/api/analytics/track/',
            {'activity_type': 'SITE_VISIT', 'visitor_id': 'vis-1', 'session_id': 'ses-3', 'path': '/'},
            format='json',
        )
        self.assertEqual(resp3.status_code, 201)

        # Admin path visit must be ignored
        resp_admin = self.client.post(
            '/api/analytics/track/',
            {'activity_type': 'SITE_VISIT', 'visitor_id': 'vis-admin', 'session_id': 'ses-a', 'path': '/admin'},
            format='json',
        )
        self.assertEqual(resp_admin.status_code, 200)
        self.assertFalse(resp_admin.data['recorded'])

        self.client.force_authenticate(user=self.admin_user)
        analytics_resp = self.client.get('/api/admin/analytics/')
        self.assertEqual(analytics_resp.status_code, 200)

        visitors = analytics_resp.data['visitors']
        self.assertEqual(visitors['total_visits'], 3)
        self.assertEqual(visitors['unique_visitors'], 2)
        self.assertEqual(visitors['returning_visitors'], 1)
        self.assertEqual(visitors['daily']['total_visits'], 3)
        self.assertEqual(visitors['weekly']['total_visits'], 3)
        self.assertEqual(visitors['monthly']['total_visits'], 3)

    def test_daily_weekly_monthly_visitor_windows(self):
        old_visit = SiteActivityLog.objects.create(
            activity_type=SiteActivityLog.ACTIVITY_SITE_VISIT,
            visitor_id='vis-old',
            session_id='ses-old',
            path='/',
        )
        SiteActivityLog.objects.filter(pk=old_visit.pk).update(
            created_at=timezone.now() - timedelta(days=12)
        )
        very_old_visit = SiteActivityLog.objects.create(
            activity_type=SiteActivityLog.ACTIVITY_SITE_VISIT,
            visitor_id='vis-very-old',
            session_id='ses-very-old',
            path='/',
        )
        SiteActivityLog.objects.filter(pk=very_old_visit.pk).update(
            created_at=timezone.now() - timedelta(days=45)
        )
        SiteActivityLog.objects.create(
            activity_type=SiteActivityLog.ACTIVITY_SITE_VISIT,
            visitor_id='vis-today',
            session_id='ses-today',
            path='/',
        )

        self.client.force_authenticate(user=self.admin_user)
        resp = self.client.get('/api/admin/analytics/')
        self.assertEqual(resp.status_code, 200)
        visitors = resp.data['visitors']
        self.assertEqual(visitors['total_visits'], 3)
        self.assertEqual(visitors['daily']['total_visits'], 1)
        self.assertEqual(visitors['weekly']['total_visits'], 1)
        self.assertEqual(visitors['monthly']['total_visits'], 2)

    def test_event_register_clicks_and_completion_rates(self):
        for _ in range(2):
            resp = self.client.post(
                '/api/analytics/track/',
                {
                    'activity_type': 'EVENT_REGISTER_CLICK',
                    'category': 'Graphic Design',
                    'visitor_id': 'vis-10',
                    'session_id': 'ses-10',
                    'path': '/#categories',
                },
                format='json',
            )
            self.assertEqual(resp.status_code, 201)

        ParticipantRegistration.objects.create(
            full_name='Asha Designer',
            email='asha@example.com',
            phone='+919876543210',
            category='Graphic Design',
            role='Designer',
            registration_status=ParticipantRegistration.STATUS_CONFIRMED,
        )

        # Invalid category must be rejected
        bad_resp = self.client.post(
            '/api/analytics/track/',
            {
                'activity_type': 'EVENT_REGISTER_CLICK',
                'category': 'Unknown Track',
                'visitor_id': 'vis-10',
            },
            format='json',
        )
        self.assertEqual(bad_resp.status_code, 400)

        # Unauthenticated access to admin analytics must fail
        unauth_resp = self.client.get('/api/admin/analytics/')
        self.assertEqual(unauth_resp.status_code, 401)

        self.client.force_authenticate(user=self.admin_user)
        resp = self.client.get('/api/admin/analytics/?activity_type=EVENT_REGISTER_CLICK')
        self.assertEqual(resp.status_code, 200)

        breakdown = {row['category']: row for row in resp.data['events']['breakdown']}
        self.assertEqual(len(breakdown), 5)
        self.assertEqual(breakdown['Graphic Design']['form_opened'], 2)
        self.assertEqual(breakdown['Graphic Design']['registration_completed'], 1)
        self.assertEqual(breakdown['Graphic Design']['completion_rate'], 50.0)
        self.assertEqual(resp.data['logs']['count'], 2)
