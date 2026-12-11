"""Rebuild a registration from the backup sheet when the database no longer has it.

On a host that rebuilds its disk every deploy, the database is temporary and the sheet is
not. That is survivable for the dashboard, but not for the participant: the upload link in
their confirmation email is keyed on their checkout reference, and once the row is gone the
link answers "Registration not found" and they cannot submit the work they paid for.

So when a lookup misses, we ask the sheet. If it holds a row for that reference, the
registration is recreated from it - including a captured payment when the sheet says the fee
was paid, because that is what lets the upload go through to Drive.

This is recovery, not a source of new registrations: a reference that is not already in the
sheet produces nothing.
"""

import logging
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from registration_app.models import ParticipantRegistration, PaymentTransaction
from registration_app.services import sheet_backup

logger = logging.getLogger(__name__)

PAID_VALUES = {'paid', 'captured', 'successful', 'success'}


def restore(reference: str):
    """Recreate the registration for `reference` from the sheet. Returns it, or None."""
    reference = (reference or '').strip().upper()
    if not reference:
        return None

    row = sheet_backup.find_row(reference)
    if not row:
        return None

    try:
        with transaction.atomic():
            registration = _build_registration(reference, row)
            if registration is None:
                return None
            if _looks_paid(row):
                _attach_payment(registration, row)
    except Exception:
        logger.exception('Could not restore %s from the backup sheet', reference)
        return None

    logger.info('Restored %s from the backup sheet', reference)
    return registration


def _build_registration(reference: str, row: dict):
    existing = ParticipantRegistration.objects.filter(checkout_reference=reference).first()
    if existing:
        return existing

    category = row.get('category', '')
    role = row.get('role', '')
    if not _is_choice(category, ParticipantRegistration.CATEGORY_CHOICES):
        logger.warning('Sheet row %s has an unrecognised category %r; not restoring.',
                       reference, category)
        return None
    if not _is_choice(role, ParticipantRegistration.ROLE_CHOICES):
        role = ParticipantRegistration.ROLE_CHOICES[-1][0]

    registration = ParticipantRegistration(
        full_name=row.get('full_name', '') or 'Participant',
        email=row.get('email', ''),
        phone=row.get('phone', ''),
        category=category,
        role=role,
        portfolio_url=row.get('portfolio_url', ''),
        checkout_reference=reference,
        registration_status=row.get('registration_status')
        or ParticipantRegistration.STATUS_CONFIRMED,
        google_drive_folder_url=row.get('drive_folder_url', ''),
    )

    # Keep the ID the participant was given, but only if nothing else holds it. The counter
    # restarts from 1 whenever the database is rebuilt, so the same ID can already belong to
    # somebody else; the checkout reference is what the link uses either way.
    official = (row.get('key') or '').strip().upper()
    if official.startswith('SBH') and not ParticipantRegistration.objects.filter(
        registration_id=official
    ).exists():
        registration.registration_id = official

    try:
        registration.save()
    except IntegrityError:
        logger.exception('Restoring %s collided with an existing row', reference)
        return ParticipantRegistration.objects.filter(checkout_reference=reference).first()
    return registration


def _attach_payment(registration, row: dict) -> None:
    if registration.payments.filter(payment_status=PaymentTransaction.STATUS_CAPTURED).exists():
        return

    payment = PaymentTransaction(
        registration=registration,
        payment_reference_id=registration.checkout_reference,
        payment_method_type=PaymentTransaction.METHOD_PAYMENT_LINK,
        payment_status=PaymentTransaction.STATUS_CAPTURED,
        amount=_amount(row),
        currency='INR',
    )
    # These are unique across the table. A sheet re-read must not fail because the same
    # Razorpay id is already recorded, so they are dropped rather than fought over.
    for field, value in (
        ('razorpay_payment_id', row.get('razorpay_payment_id')),
        ('razorpay_order_id', row.get('razorpay_order_id')),
    ):
        value = (value or '').strip()
        if value and not PaymentTransaction.objects.filter(**{field: value}).exists():
            setattr(payment, field, value)

    try:
        payment.save()
    except IntegrityError:
        logger.exception('Could not attach the restored payment for %s',
                         registration.checkout_reference)


def _looks_paid(row: dict) -> bool:
    return (row.get('payment_status') or '').strip().lower() in PAID_VALUES


def _amount(row: dict) -> Decimal:
    try:
        return Decimal((row.get('amount') or '').strip() or '0')
    except (InvalidOperation, ValueError):
        return Decimal('0')


def _is_choice(value: str, choices) -> bool:
    return bool(value) and value in {choice[0] for choice in choices}
