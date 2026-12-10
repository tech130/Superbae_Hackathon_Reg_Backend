"""Mirror registrations into the backup Google Sheet whenever anything about one changes.

Hooking post_save rather than calling the mirror from each step of the workflow means the sheet
tracks registration, payment capture, confirmation and Drive upload without any of those code paths
having to remember to push. The script upserts by Registration ID, so repeated pushes for the same
participant overwrite one row instead of appending duplicates.

Every push waits for the transaction to commit - a row describing a registration that was rolled
back would be worse than no row - and runs on a daemon thread, so a slow or unreachable spreadsheet
can never delay a checkout response.
"""
import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from registration_app.models import (
    ParticipantRegistration,
    PaymentTransaction,
    UploadedSubmission,
)
from registration_app.services import sheet_backup

logger = logging.getLogger(__name__)


def _mirror(registration) -> None:
    if registration is None or not sheet_backup.configured():
        return
    pk = registration.pk

    def _push():
        try:
            fresh = ParticipantRegistration.objects.filter(pk=pk).first()
            if fresh is not None:
                sheet_backup.send_async(fresh)
        except Exception:
            logger.exception('Sheet backup could not be queued for registration %s', pk)

    transaction.on_commit(_push)


@receiver(post_save, sender=ParticipantRegistration, dispatch_uid='sheet_backup_registration')
def registration_saved(sender, instance, **kwargs):
    _mirror(instance)


@receiver(post_save, sender=PaymentTransaction, dispatch_uid='sheet_backup_payment')
def payment_saved(sender, instance, **kwargs):
    _mirror(instance.registration)


@receiver(post_save, sender=UploadedSubmission, dispatch_uid='sheet_backup_submission')
def submission_saved(sender, instance, **kwargs):
    _mirror(instance.registration)
