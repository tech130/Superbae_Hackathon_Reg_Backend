import os
import uuid
from decimal import Decimal
from django.db import models, transaction
from django.utils.text import get_valid_filename


def staged_submission_upload_path(instance, filename: str) -> str:
    safe_name = get_valid_filename(os.path.basename(filename))
    reg_code = 'unassigned'
    if instance.registration_id:
        reg_code = instance.registration.registration_id or instance.registration.checkout_reference or 'unassigned'
    unique_prefix = uuid.uuid4().hex[:8]
    return f'pending_submissions/{reg_code}/{unique_prefix}_{safe_name}'


class ParticipantRegistration(models.Model):
    CATEGORY_CONTENT_CREATION = 'Content Creation'
    CATEGORY_UI_UX_DESIGN = 'UI/UX Design'
    CATEGORY_CREATIVE_PRODUCT_ADS = 'Creative Product Ads'
    CATEGORY_PRODUCT_VIDEO_SHOOTING = 'Product Video Shooting'
    CATEGORY_GRAPHIC_DESIGN = 'Graphic Design'

    CATEGORY_CHOICES = [
        (CATEGORY_CONTENT_CREATION, 'Content Creation'),
        (CATEGORY_UI_UX_DESIGN, 'UI/UX Design'),
        (CATEGORY_CREATIVE_PRODUCT_ADS, 'Creative Product Ads'),
        (CATEGORY_PRODUCT_VIDEO_SHOOTING, 'Product Video Shooting'),
        (CATEGORY_GRAPHIC_DESIGN, 'Graphic Design'),
    ]

    ROLE_STUDENT = 'Student'
    ROLE_FREELANCER = 'Freelancer'
    ROLE_WORKING_PROFESSIONAL = 'Working Professional'
    ROLE_CONTENT_CREATOR = 'Content Creator'
    ROLE_DESIGNER = 'Designer'
    ROLE_OTHER = 'Other'

    ROLE_CHOICES = [
        (ROLE_STUDENT, 'Student'),
        (ROLE_FREELANCER, 'Freelancer'),
        (ROLE_WORKING_PROFESSIONAL, 'Working Professional'),
        (ROLE_CONTENT_CREATOR, 'Content Creator'),
        (ROLE_DESIGNER, 'Designer'),
        (ROLE_OTHER, 'Other'),
    ]

    STATUS_PENDING_PAYMENT = 'PENDING_PAYMENT'
    STATUS_PAYMENT_FAILED = 'PAYMENT_FAILED'
    STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING = 'PAYMENT_VERIFIED_UPLOAD_PENDING'
    STATUS_CONFIRMED = 'CONFIRMED'

    REGISTRATION_STATUS_CHOICES = [
        (STATUS_PENDING_PAYMENT, 'Pending Payment'),
        (STATUS_PAYMENT_FAILED, 'Payment Failed'),
        (STATUS_PAYMENT_VERIFIED_UPLOAD_PENDING, 'Payment Verified - Drive Upload Pending'),
        (STATUS_CONFIRMED, 'Confirmed'),
    ]

    checkout_reference = models.CharField(max_length=24, unique=True, db_index=True, editable=False)
    registration_id = models.CharField(
        max_length=24,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        editable=False,
    )
    idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True, db_index=True)

    full_name = models.CharField(max_length=150)
    category = models.CharField(max_length=50, choices=CATEGORY_CHOICES, db_index=True)
    role = models.CharField(max_length=50, choices=ROLE_CHOICES, db_index=True)
    email = models.EmailField(max_length=254, db_index=True)
    phone = models.CharField(max_length=20, db_index=True)
    portfolio_url = models.URLField(max_length=500, blank=True, default='')

    google_drive_folder_id = models.CharField(max_length=128, blank=True, default='')
    google_drive_folder_url = models.URLField(max_length=500, blank=True, default='')

    registration_status = models.CharField(
        max_length=40,
        choices=REGISTRATION_STATUS_CHOICES,
        default=STATUS_PENDING_PAYMENT,
        db_index=True,
    )

    confirmation_email_sent = models.BooleanField(default=False)
    confirmation_email_sent_at = models.DateTimeField(null=True, blank=True)
    last_email_error = models.TextField(blank=True, default='')

    # The backup sheet outlives the database on a host that rebuilds its disk, so a row that
    # never reached it is lost for good. These two say whether this registration made it.
    sheet_synced_at = models.DateTimeField(null=True, blank=True)
    last_sheet_error = models.TextField(blank=True, default='')

    registration_date = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-registration_date']
        indexes = [
            models.Index(fields=['email', 'category', 'registration_status']),
            models.Index(fields=['registration_status', 'registration_date']),
        ]

    def __str__(self) -> str:
        return f'{self.registration_id or self.checkout_reference} - {self.full_name} ({self.category})'

    @staticmethod
    def generate_checkout_reference() -> str:
        return f'CHK-{uuid.uuid4().hex[:10].upper()}'

    @classmethod
    def generate_next_registration_id(cls) -> str:
        """
        Generates sequential unique registration IDs like SBH20260001.
        Must be called inside an atomic transaction AFTER payment verification.
        """
        prefix = 'SBH2026'
        last_reg = (
            cls.objects.select_for_update()
            .filter(registration_id__startswith=prefix)
            .order_by('-registration_id')
            .first()
        )
        if last_reg and last_reg.registration_id:
            try:
                last_seq = int(last_reg.registration_id.replace(prefix, ''))
            except ValueError:
                last_seq = cls.objects.filter(registration_id__isnull=False).count()
        else:
            last_seq = 0
        return f'{prefix}{last_seq + 1:04d}'

    def assign_official_registration_id(self) -> str:
        """
        Assigns the official SBH2026XXXX Registration ID only after full payment verification.
        """
        if self.registration_id:
            return self.registration_id
        with transaction.atomic():
            locked = ParticipantRegistration.objects.select_for_update().get(pk=self.pk)
            if not locked.registration_id:
                locked.registration_id = self.generate_next_registration_id()
                locked.save(update_fields=['registration_id', 'updated_at'])
            self.registration_id = locked.registration_id
        return self.registration_id

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        if not self.checkout_reference:
            self.checkout_reference = self.generate_checkout_reference()
        super().save(*args, **kwargs)

    @property
    def drive_folder_name(self) -> str:
        """Naming convention: ParticipantName_Category_Phone

        Example: Priya Sharma_UI UX Design_+919876543210

        The phone number is in the name because participants share first names and the folder
        list is the only thing a judge sees when browsing Drive; the number is what tells two
        Priyas apart, and it is how a folder is matched back to a person by hand.
        """
        def clean(value: str) -> str:
            value = value or ''
            # A slash becomes a space, not nothing: 'UI/UX Design' must stay 'UI UX Design'
            # rather than collapsing into 'UIUX Design'.
            value = value.replace('/', ' ').replace('\\', ' ')
            # The rest Drive and Windows both dislike in a name, and none carries meaning here.
            for ch in [':', '*', '?', '"', '<', '>', '|']:
                value = value.replace(ch, '')
            return ' '.join(value.split())

        parts = [clean(self.full_name), clean(self.category), clean(self.phone)]
        return '_'.join(part for part in parts if part)

    @property
    def latest_payment(self):
        return self.payments.order_by('-created_at').first()

    def has_captured_payment(self) -> bool:
        """True once Razorpay money has actually been captured for this registration.

        Used to decide whether an upload may go through to Drive: the work of people who have not
        paid stays staged on our side instead.
        """
        return self.payments.filter(payment_status=PaymentTransaction.STATUS_CAPTURED).exists()


class PaymentTransaction(models.Model):
    STATUS_PENDING = 'PENDING'
    STATUS_CAPTURED = 'CAPTURED'
    STATUS_FAILED = 'FAILED'

    PAYMENT_STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_CAPTURED, 'Successful'),
        (STATUS_FAILED, 'Failed'),
    ]

    METHOD_ORDER = 'RAZORPAY_ORDER'
    METHOD_PAYMENT_LINK = 'RAZORPAY_PAYMENT_LINK'
    METHOD_STATIC_LINK = 'STATIC_PAYMENT_LINK'

    PAYMENT_METHOD_CHOICES = [
        (METHOD_ORDER, 'Razorpay Order'),
        (METHOD_PAYMENT_LINK, 'Razorpay Payment Link'),
        (METHOD_STATIC_LINK, 'Static Hosted Payment Link'),
    ]

    registration = models.ForeignKey(
        ParticipantRegistration,
        on_delete=models.CASCADE,
        related_name='payments',
    )
    razorpay_payment_id = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
    )
    razorpay_order_id = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
    )
    razorpay_payment_link_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_index=True,
    )
    razorpay_payment_link_url = models.URLField(max_length=500, blank=True, default='')
    payment_reference_id = models.CharField(
        max_length=64,
        blank=True,
        default='',
        db_index=True,
    )
    razorpay_signature = models.CharField(max_length=256, blank=True, default='')

    payment_method_type = models.CharField(
        max_length=32,
        choices=PAYMENT_METHOD_CHOICES,
        default=METHOD_ORDER,
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('99.00'))
    currency = models.CharField(max_length=10, default='INR')
    payment_status = models.CharField(
        max_length=25,
        choices=PAYMENT_STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )

    verified_at = models.DateTimeField(null=True, blank=True)
    webhook_event_id = models.CharField(max_length=128, blank=True, default='', db_index=True)
    webhook_processed = models.BooleanField(default=False)
    webhook_payload = models.JSONField(null=True, blank=True)
    failure_reason = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['payment_status', 'created_at']),
        ]

    def __str__(self) -> str:
        ref = self.registration.registration_id or self.registration.checkout_reference
        return f'{ref} | {self.payment_status} | {self.razorpay_payment_id or self.razorpay_order_id or "INIT"}'


class WebhookEventLog(models.Model):
    event_id = models.CharField(max_length=128, unique=True, db_index=True)
    event_type = models.CharField(max_length=64, db_index=True)
    razorpay_payment_id = models.CharField(max_length=100, blank=True, default='', db_index=True)
    payload = models.JSONField()
    processed = models.BooleanField(default=False)
    processing_notes = models.TextField(blank=True, default='')
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-received_at']

    def __str__(self) -> str:
        return f'{self.event_type} ({self.event_id})'


class UploadedSubmission(models.Model):
    UPLOAD_STAGED = 'STAGED'
    UPLOAD_UPLOADING = 'UPLOADING'
    UPLOAD_UPLOADED = 'UPLOADED'
    UPLOAD_FAILED = 'FAILED'

    UPLOAD_STATUS_CHOICES = [
        (UPLOAD_STAGED, 'Staged Locally'),
        (UPLOAD_UPLOADING, 'Uploading to Drive'),
        (UPLOAD_UPLOADED, 'Uploaded to Drive'),
        (UPLOAD_FAILED, 'Drive Upload Failed'),
    ]

    registration = models.ForeignKey(
        ParticipantRegistration,
        on_delete=models.CASCADE,
        related_name='submissions',
    )
    original_file_name = models.CharField(max_length=255)
    staged_file = models.FileField(upload_to=staged_submission_upload_path)
    file_type = models.CharField(max_length=120)
    file_extension = models.CharField(max_length=20)
    file_size = models.BigIntegerField()
    file_sha256 = models.CharField(max_length=64, blank=True, default='')

    google_drive_file_id = models.CharField(max_length=128, blank=True, default='')
    google_drive_file_url = models.URLField(max_length=500, blank=True, default='')
    upload_status = models.CharField(
        max_length=32,
        choices=UPLOAD_STATUS_CHOICES,
        default=UPLOAD_STAGED,
        db_index=True,
    )
    retry_count = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default='')
    uploaded_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self) -> str:
        ref = self.registration.registration_id or self.registration.checkout_reference
        return f'{ref} - {self.original_file_name} ({self.upload_status})'


class SiteActivityLog(models.Model):
    ACTIVITY_SITE_VISIT = 'SITE_VISIT'
    ACTIVITY_EVENT_REGISTER_CLICK = 'EVENT_REGISTER_CLICK'

    ACTIVITY_TYPE_CHOICES = [
        (ACTIVITY_SITE_VISIT, 'Website Visit'),
        (ACTIVITY_EVENT_REGISTER_CLICK, 'Event Register Click'),
    ]

    activity_type = models.CharField(
        max_length=40,
        choices=ACTIVITY_TYPE_CHOICES,
        db_index=True,
    )
    category = models.CharField(max_length=100, blank=True, default='', db_index=True)
    visitor_id = models.CharField(max_length=64, blank=True, default='', db_index=True)
    session_id = models.CharField(max_length=64, blank=True, default='', db_index=True)
    is_returning_visitor = models.BooleanField(default=False)
    path = models.CharField(max_length=255, blank=True, default='/')
    referrer = models.CharField(max_length=500, blank=True, default='')
    user_agent = models.CharField(max_length=500, blank=True, default='')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['activity_type', 'created_at']),
            models.Index(fields=['activity_type', 'category', 'created_at']),
        ]

    def __str__(self) -> str:
        target = f' ({self.category})' if self.category else ''
        return f'{self.activity_type}{target} | {self.visitor_id or "anonymous"}'

