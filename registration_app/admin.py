from django.contrib import admin
from .models import (
    ParticipantRegistration,
    PaymentTransaction,
    UploadedSubmission,
    WebhookEventLog,
)


@admin.register(ParticipantRegistration)
class ParticipantRegistrationAdmin(admin.ModelAdmin):
    list_display = (
        'registration_id',
        'checkout_reference',
        'full_name',
        'category',
        'role',
        'email',
        'registration_status',
        'confirmation_email_sent',
        'registration_date',
    )
    list_filter = ('category', 'role', 'registration_status', 'confirmation_email_sent')
    search_fields = ('registration_id', 'checkout_reference', 'full_name', 'email', 'phone')
    readonly_fields = ('registration_id', 'checkout_reference', 'registration_date', 'updated_at')


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = (
        'registration',
        'payment_status',
        'payment_method_type',
        'payment_reference_id',
        'amount',
        'razorpay_payment_id',
        'razorpay_payment_link_id',
        'verified_at',
        'created_at',
    )
    list_filter = ('payment_status', 'payment_method_type', 'webhook_processed')
    search_fields = (
        'razorpay_payment_id',
        'razorpay_payment_link_id',
        'payment_reference_id',
        'razorpay_order_id',
        'registration__registration_id',
    )


@admin.register(UploadedSubmission)
class UploadedSubmissionAdmin(admin.ModelAdmin):
    list_display = (
        'registration',
        'original_file_name',
        'file_type',
        'file_size',
        'upload_status',
        'retry_count',
        'uploaded_at',
    )
    list_filter = ('upload_status', 'file_extension')
    search_fields = ('original_file_name', 'registration__registration_id', 'google_drive_file_id')


@admin.register(WebhookEventLog)
class WebhookEventLogAdmin(admin.ModelAdmin):
    list_display = ('event_id', 'event_type', 'razorpay_payment_id', 'processed', 'received_at')
    list_filter = ('event_type', 'processed')
    search_fields = ('event_id', 'razorpay_payment_id')
