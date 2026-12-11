from django.urls import path
from registration_app.views import (
    AdminAnalyticsView,
    AdminDashboardStatsView,
    AdminExportView,
    AdminLoginView,
    AdminLogoutView,
    AdminMeView,
    AdminRegistrationDetailView,
    AdminRegistrationListView,
    AdminResendEmailView,
    AdminRetryDriveUploadView,
    AdminSignupView,
    PaymentFailedReportView,
    PaymentVerifyView,
    PublicConfigView,
    RazorpayWebhookView,
    RegistrationCreateView,
    RegistrationInitiatePaymentView,
    RegistrationStatusView,
    RegistrationSubmissionUploadView,
    SiteActivityTrackView,
    SubmissionDownloadView,
)

urlpatterns = [
    # Public Configuration & Registration APIs
    path('config/', PublicConfigView.as_view(), name='public-config'),
    path('analytics/track/', SiteActivityTrackView.as_view(), name='analytics-track'),
    path('registrations/', RegistrationCreateView.as_view(), name='registration-create'),
    path(
        'registrations/<str:registration_id>/upload/',
        RegistrationSubmissionUploadView.as_view(),
        name='registration-upload',
    ),
    path(
        'registrations/<str:registration_id>/initiate-payment/',
        RegistrationInitiatePaymentView.as_view(),
        name='registration-initiate-payment',
    ),
    path(
        'registrations/<str:registration_id>/status/',
        RegistrationStatusView.as_view(),
        name='registration-status',
    ),
    path(
        'submissions/<int:submission_id>/download/',
        SubmissionDownloadView.as_view(),
        name='submission-download',
    ),
    # Payment Verification & Webhook APIs
    path('payments/verify/', PaymentVerifyView.as_view(), name='payment-verify'),
    path('payments/mark-failed/', PaymentFailedReportView.as_view(), name='payment-mark-failed'),
    path('payments/webhook/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
    # Admin APIs
    path('admin/signup/', AdminSignupView.as_view(), name='admin-signup'),
    path('admin/login/', AdminLoginView.as_view(), name='admin-login'),
    path('admin/logout/', AdminLogoutView.as_view(), name='admin-logout'),
    path('admin/me/', AdminMeView.as_view(), name='admin-me'),
    path('admin/dashboard/', AdminDashboardStatsView.as_view(), name='admin-dashboard-stats'),
    path('admin/analytics/', AdminAnalyticsView.as_view(), name='admin-analytics'),
    path('admin/registrations/', AdminRegistrationListView.as_view(), name='admin-registration-list'),
    path(
        'admin/registrations/<str:registration_id>/',
        AdminRegistrationDetailView.as_view(),
        name='admin-registration-detail',
    ),
    path(
        'admin/registrations/<str:registration_id>/retry-drive-upload/',
        AdminRetryDriveUploadView.as_view(),
        name='admin-retry-drive-upload',
    ),
    path(
        'admin/registrations/<str:registration_id>/resend-email/',
        AdminResendEmailView.as_view(),
        name='admin-resend-email',
    ),
    path('admin/export/', AdminExportView.as_view(), name='admin-export'),
]
