import hashlib
import os
import re
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from registration_app.models import (
    ParticipantRegistration,
    PaymentTransaction,
    SiteActivityLog,
    UploadedSubmission,
)

User = get_user_model()

PHONE_REGEX = re.compile(r'^\+?[1-9]\d{7,14}$')


def validate_uploaded_creative_file(uploaded_file) -> dict:
    if not uploaded_file:
        raise serializers.ValidationError('A creative submission file is required.')

    file_name = os.path.basename(uploaded_file.name or '').strip()
    if not file_name:
        raise serializers.ValidationError('Uploaded file must have a valid filename.')

    _, ext = os.path.splitext(file_name)
    ext = ext.lower()
    if ext not in settings.ALLOWED_UPLOAD_EXTENSIONS:
        allowed_list = ', '.join(sorted(settings.ALLOWED_UPLOAD_EXTENSIONS))
        raise serializers.ValidationError(
            f'Unsupported file type "{ext or "unknown"}". Allowed types: {allowed_list}'
        )

    if uploaded_file.size <= 0:
        raise serializers.ValidationError('Uploaded file cannot be empty.')

    if uploaded_file.size > settings.MAX_UPLOAD_SIZE_BYTES:
        raise serializers.ValidationError(
            f'File "{file_name}" exceeds maximum allowed size of {settings.MAX_UPLOAD_SIZE_MB} MB.'
        )

    hasher = hashlib.sha256()
    for chunk in uploaded_file.chunks():
        hasher.update(chunk)
    uploaded_file.seek(0)

    return {
        'original_file_name': file_name,
        'file_extension': ext,
        'file_type': getattr(uploaded_file, 'content_type', '') or 'application/octet-stream',
        'file_size': uploaded_file.size,
        'file_sha256': hasher.hexdigest(),
    }


class RegistrationCreateSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150, trim_whitespace=True)
    category = serializers.ChoiceField(choices=ParticipantRegistration.CATEGORY_CHOICES)
    role = serializers.ChoiceField(choices=ParticipantRegistration.ROLE_CHOICES)
    email = serializers.EmailField(max_length=254)
    phone = serializers.CharField(max_length=20, trim_whitespace=True)
    portfolio_url = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    idempotency_key = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')

    def validate_full_name(self, value: str) -> str:
        cleaned = ' '.join(value.split())
        if len(cleaned) < 2:
            raise serializers.ValidationError('Full Name must be at least 2 characters long.')
        return cleaned

    def validate_email(self, value: str) -> str:
        return value.strip().lower()

    def validate_phone(self, value: str) -> str:
        normalized = re.sub(r'[\s\-\(\)]+', '', value.strip())
        # Normalize 10-digit Indian mobile numbers to +91XXXXXXXXXX if desired or keep digits clean
        if re.fullmatch(r'[6-9]\d{9}', normalized):
            return f'+91{normalized}'
        if re.fullmatch(r'91[6-9]\d{9}', normalized):
            return f'+{normalized}'
        if not PHONE_REGEX.match(normalized):
            raise serializers.ValidationError(
                'Enter a valid phone number (e.g. +91 9876543210 or 10-digit mobile number).'
            )
        return normalized

    def validate_portfolio_url(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return ''
        if not re.match(r'^https?://', cleaned, re.IGNORECASE):
            cleaned = f'https://{cleaned}'
        validator = URLValidator(schemes=['http', 'https'])
        try:
            validator(cleaned)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                'Enter a valid portfolio URL (LinkedIn, GitHub, or personal website).'
            ) from exc
        parsed = urlparse(cleaned)
        if '.' not in parsed.netloc:
            raise serializers.ValidationError('Portfolio URL must include a valid domain name.')
        return cleaned


class UploadedSubmissionPublicSerializer(serializers.ModelSerializer):
    class Meta:
        model = UploadedSubmission
        fields = [
            'id',
            'original_file_name',
            'file_type',
            'file_extension',
            'file_size',
            'upload_status',
            'last_error',
            'uploaded_at',
        ]


class PaymentTransactionPublicSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentTransaction
        fields = [
            'razorpay_payment_id',
            'razorpay_order_id',
            'razorpay_payment_link_id',
            'razorpay_payment_link_url',
            'payment_reference_id',
            'payment_method_type',
            'amount',
            'currency',
            'payment_status',
            'verified_at',
            'failure_reason',
            'created_at',
        ]


class PublicRegistrationStatusSerializer(serializers.ModelSerializer):
    submissions = UploadedSubmissionPublicSerializer(many=True, read_only=True)
    latest_payment = serializers.SerializerMethodField()
    whatsapp_group_url = serializers.SerializerMethodField()

    class Meta:
        model = ParticipantRegistration
        fields = [
            'checkout_reference',
            'registration_id',
            'full_name',
            'category',
            'role',
            'email',
            'phone',
            'portfolio_url',
            'registration_status',
            'confirmation_email_sent',
            'registration_date',
            'submissions',
            'latest_payment',
            'whatsapp_group_url',
        ]

    def get_latest_payment(self, obj):
        txn = obj.payments.order_by('-created_at').first()
        if not txn:
            return None
        return PaymentTransactionPublicSerializer(txn).data

    def get_whatsapp_group_url(self, obj):
        if obj.registration_status != ParticipantRegistration.STATUS_CONFIRMED:
            return None
        return getattr(settings, 'WHATSAPP_GROUP_INVITE_URL', '') or None


class PaymentVerifySerializer(serializers.Serializer):
    registration_id = serializers.CharField(max_length=24)
    razorpay_order_id = serializers.CharField(max_length=100)
    razorpay_payment_id = serializers.CharField(max_length=100)
    razorpay_signature = serializers.CharField(max_length=256)


class PaymentFailedReportSerializer(serializers.Serializer):
    registration_id = serializers.CharField(max_length=24)
    razorpay_order_id = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    razorpay_payment_id = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    failure_reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default='Payment cancelled or failed')


class AdminUploadedSubmissionSerializer(serializers.ModelSerializer):
    download_url = serializers.SerializerMethodField()

    def get_download_url(self, obj) -> str:
        """A link that downloads the entry even when it never reached Drive."""
        from registration_app import downloads

        return downloads.absolute_url_for(obj) if obj.staged_file else ''

    class Meta:
        model = UploadedSubmission
        fields = [
            'id',
            'download_url',
            'original_file_name',
            'file_type',
            'file_extension',
            'file_size',
            'google_drive_file_id',
            'google_drive_file_url',
            'upload_status',
            'retry_count',
            'last_error',
            'uploaded_at',
            'created_at',
        ]


class AdminPaymentTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentTransaction
        fields = [
            'id',
            'razorpay_payment_id',
            'razorpay_order_id',
            'razorpay_payment_link_id',
            'razorpay_payment_link_url',
            'payment_reference_id',
            'payment_method_type',
            'amount',
            'currency',
            'payment_status',
            'verified_at',
            'webhook_event_id',
            'webhook_processed',
            'failure_reason',
            'created_at',
        ]


class AdminRegistrationSerializer(serializers.ModelSerializer):
    latest_payment_status = serializers.SerializerMethodField()
    razorpay_payment_id = serializers.SerializerMethodField()
    payment_reference_id = serializers.SerializerMethodField()
    razorpay_payment_link_id = serializers.SerializerMethodField()
    payment_amount = serializers.SerializerMethodField()
    submissions = AdminUploadedSubmissionSerializer(many=True, read_only=True)
    payments = AdminPaymentTransactionSerializer(many=True, read_only=True)

    class Meta:
        model = ParticipantRegistration
        fields = [
            'id',
            'checkout_reference',
            'registration_id',
            'full_name',
            'category',
            'role',
            'email',
            'phone',
            'portfolio_url',
            'google_drive_folder_id',
            'google_drive_folder_url',
            'registration_status',
            'latest_payment_status',
            'razorpay_payment_id',
            'payment_reference_id',
            'razorpay_payment_link_id',
            'payment_amount',
            'confirmation_email_sent',
            'confirmation_email_sent_at',
            'last_email_error',
            'sheet_synced_at',
            'last_sheet_error',
            'registration_date',
            'updated_at',
            'submissions',
            'payments',
        ]

    def _get_primary_payment(self, obj):
        captured = obj.payments.filter(payment_status=PaymentTransaction.STATUS_CAPTURED).first()
        if captured:
            return captured
        return obj.payments.order_by('-created_at').first()

    def get_latest_payment_status(self, obj) -> str:
        txn = self._get_primary_payment(obj)
        return txn.payment_status if txn else PaymentTransaction.STATUS_PENDING

    def get_razorpay_payment_id(self, obj) -> str:
        txn = self._get_primary_payment(obj)
        return (txn.razorpay_payment_id or '') if txn else ''

    def get_payment_reference_id(self, obj) -> str:
        txn = self._get_primary_payment(obj)
        return (txn.payment_reference_id or obj.registration_id or obj.checkout_reference) if txn else (obj.registration_id or obj.checkout_reference)

    def get_razorpay_payment_link_id(self, obj) -> str:
        txn = self._get_primary_payment(obj)
        return (txn.razorpay_payment_link_id or '') if txn else ''

    def get_payment_amount(self, obj) -> str:
        txn = self._get_primary_payment(obj)
        return str(txn.amount if txn else settings.HACKATHON_FEE_INR)


class AdminLoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True)


class AdminSignupSerializer(serializers.Serializer):
    """Creates a new full-access administrator.

    An administrator can read every participant's name, email, phone and payment identifiers, so the
    signup code is what stops anyone who finds the URL from granting themselves that. Django's own
    password validators are applied, which is what rejects "12345678" and the like.
    """

    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(required=False, allow_blank=True)
    password = serializers.CharField(write_only=True)
    confirm_password = serializers.CharField(write_only=True)
    signup_code = serializers.CharField(write_only=True, required=False, allow_blank=True)

    def validate_username(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Please choose a username.')
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError('That username is already taken.')
        return value

    def validate_email(self, value):
        value = (value or '').strip()
        if value and User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('An account with that email already exists.')
        return value

    def validate_signup_code(self, value):
        expected = getattr(settings, 'ADMIN_SIGNUP_CODE', '').strip()
        if not expected:
            raise serializers.ValidationError(
                'Admin signup is switched off. Set ADMIN_SIGNUP_CODE in the backend environment '
                'to allow new administrators to be created.'
            )
        if (value or '').strip() != expected:
            raise serializers.ValidationError('That signup code is not correct.')
        return value

    def validate(self, attrs):
        # Enforced here rather than on the field so the code is checked even when it is missing
        # from the request entirely. Re-raised against the field so the form can highlight it.
        try:
            self.validate_signup_code(attrs.get('signup_code', ''))
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({'signup_code': exc.detail})

        if attrs['password'] != attrs['confirm_password']:
            raise serializers.ValidationError(
                {'confirm_password': ['The two passwords do not match.']}
            )
        try:
            validate_password(attrs['password'])
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)})
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(
            username=validated_data['username'],
            email=validated_data.get('email', ''),
            password=validated_data['password'],
            is_staff=True,
            is_superuser=True,
        )


class SiteActivityTrackSerializer(serializers.Serializer):
    activity_type = serializers.ChoiceField(choices=SiteActivityLog.ACTIVITY_TYPE_CHOICES)
    category = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    visitor_id = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    session_id = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    path = serializers.CharField(max_length=255, required=False, allow_blank=True, default='/')
    referrer = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')

    def validate(self, attrs):
        activity_type = attrs['activity_type']
        category = (attrs.get('category') or '').strip()
        valid_categories = {c[0] for c in ParticipantRegistration.CATEGORY_CHOICES}

        if activity_type == SiteActivityLog.ACTIVITY_EVENT_REGISTER_CLICK:
            if not category or category not in valid_categories:
                raise serializers.ValidationError(
                    {'category': 'A valid hackathon event category is required.'}
                )
        else:
            category = ''

        attrs['category'] = category
        attrs['visitor_id'] = (attrs.get('visitor_id') or '').strip()[:64]
        attrs['session_id'] = (attrs.get('session_id') or '').strip()[:64]
        attrs['path'] = ((attrs.get('path') or '/').strip() or '/')[:255]
        attrs['referrer'] = (attrs.get('referrer') or '').strip()[:500]
        return attrs


class SiteActivityLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteActivityLog
        fields = [
            'id',
            'activity_type',
            'category',
            'visitor_id',
            'session_id',
            'is_returning_visitor',
            'path',
            'referrer',
            'user_agent',
            'created_at',
        ]

