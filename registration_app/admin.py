from django.conf import settings
from django.contrib import admin
from django.utils.html import format_html, format_html_join

from .services import sheet_backup
from .models import (
    ParticipantRegistration,
    PaymentTransaction,
    SiteActivityLog,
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
        'sheet_status',
        'drive_folder',
        'registration_date',
    )
    list_filter = ('category', 'role', 'registration_status', 'confirmation_email_sent')
    search_fields = ('registration_id', 'checkout_reference', 'full_name', 'email', 'phone')
    readonly_fields = (
        'registration_id', 'checkout_reference', 'registration_date', 'updated_at',
        'drive_links', 'backup_sheet',
    )
    actions = ('resend_to_backup_sheet',)

    def sheet_status(self, obj):
        """Whether this registration reached the backup sheet, which outlives the database."""
        if obj.last_sheet_error:
            return format_html('<span style="color:#b00">Failed</span>')
        if obj.sheet_synced_at:
            return 'Synced'
        return '-'
    sheet_status.short_description = 'Sheet'

    def drive_folder(self, obj):
        """Clickable Drive folder, so the work can be opened straight from the list."""
        if not obj.google_drive_folder_url:
            return '-'
        return format_html('<a href="{}" target="_blank" rel="noopener">Open folder</a>',
                           obj.google_drive_folder_url)
    drive_folder.short_description = 'Drive'

    def drive_links(self, obj):
        """The folder plus every uploaded file, on the registration's own page."""
        rows = []
        if obj.google_drive_folder_url:
            rows.append(('Folder', obj.google_drive_folder_url))
        for sub in obj.submissions.all():
            if sub.google_drive_file_url:
                rows.append((sub.original_file_name, sub.google_drive_file_url))
        if not rows:
            return 'Nothing uploaded to Drive yet.'
        return format_html_join(
            format_html('<br>'),
            '<a href="{}" target="_blank" rel="noopener">{}</a>',
            ((url, label) for label, url in rows),
        )
    drive_links.short_description = 'Drive links'

    def backup_sheet(self, obj):
        url = getattr(settings, 'SHEET_BACKUP_SHEET_URL', '')
        if not url:
            return 'Not configured.'
        state = 'mirroring is on' if sheet_backup.configured() else 'mirroring is OFF (no webhook URL set)'
        return format_html('<a href="{}" target="_blank" rel="noopener">Open backup sheet</a> &mdash; {}',
                           url, state)
    backup_sheet.short_description = 'Backup sheet'

    @admin.action(description='Re-send selected registrations to the backup sheet')
    def resend_to_backup_sheet(self, request, queryset):
        if not sheet_backup.configured():
            self.message_user(request, 'The backup sheet is not configured (GOOGLE_SHEETS_ID), so nothing was sent.',
                              level='warning')
            return
        sent = sum(1 for registration in queryset if sheet_backup.send(registration))
        total = queryset.count()
        self.message_user(
            request,
            f'{sent} of {total} registration(s) written to the backup sheet.',
            level='success' if sent == total else 'warning',
        )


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


@admin.register(SiteActivityLog)
class SiteActivityLogAdmin(admin.ModelAdmin):
    list_display = (
        'activity_type',
        'category',
        'visitor_id',
        'is_returning_visitor',
        'path',
        'created_at',
    )
    list_filter = ('activity_type', 'category', 'is_returning_visitor')
    search_fields = ('visitor_id', 'session_id', 'category', 'path')
    readonly_fields = ('created_at',)

