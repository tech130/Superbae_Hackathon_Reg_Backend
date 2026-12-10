import hashlib
import os
import re
from urllib.parse import urlparse

from django.conf import settings
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from registration_app.models import (
    ParticipantRegistration,
    PaymentTransaction,
    UploadedSubmission,
)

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
    class Meta:
        model = UploadedSubmission
        fields = [
            'id',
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
