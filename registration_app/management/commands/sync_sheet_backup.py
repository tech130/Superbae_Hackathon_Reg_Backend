"""Push existing registrations into the backup Google Sheet.

Use it once to seed the sheet with everyone who registered
before the mirroring existed, and any time you want to prove the connection works end to end.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from registration_app.models import ParticipantRegistration
from registration_app.services import sheet_backup


class Command(BaseCommand):
    help = 'Mirror registrations into the backup Google Sheet.'

    def add_arguments(self, parser):
        parser.add_argument('--only', help='A single registration ID or checkout reference.')
        parser.add_argument('--confirmed-only', action='store_true',
                            help='Skip registrations that never completed payment.')
        parser.add_argument('--failed-only', action='store_true',
                            help='Only registrations whose last sheet write failed.')
        parser.add_argument('--dry-run', action='store_true',
                            help='Print the rows that would be sent, without sending them.')

    def handle(self, *args, **options):
        if not options['dry_run'] and not sheet_backup.configured():
            raise CommandError(
                'The backup sheet is not configured. Set GOOGLE_SHEETS_ID in .env, and make sure '
                'the Drive service account credentials are in place.'
            )

        rows = ParticipantRegistration.objects.all().order_by('registration_date')
        if options['only']:
            value = options['only'].strip()
            rows = rows.filter(registration_id=value) | rows.filter(checkout_reference=value)
        if options['confirmed_only']:
            rows = rows.filter(registration_status=ParticipantRegistration.STATUS_CONFIRMED)
        if options['failed_only']:
            # Replaying everything rewrites rows that are already correct and burns API quota;
            # this picks out only the ones known to have missed.
            rows = rows.exclude(last_sheet_error='')

        total = rows.count()
        if not total:
            self.stdout.write(self.style.WARNING('No registrations matched.'))
            return

        self.stdout.write(f'Mirroring {total} registration(s) to {settings.SHEET_BACKUP_SHEET_URL}')
        sent = failed = 0
        for registration in rows.iterator():
            label = registration.registration_id or registration.checkout_reference
            if options['dry_run']:
                self.stdout.write(f'  would send {label}: {sheet_backup.build_row(registration)}')
                continue
            if sheet_backup.send(registration):
                sent += 1
                self.stdout.write(self.style.SUCCESS(f'  sent {label}'))
            else:
                failed += 1
                self.stdout.write(self.style.ERROR(f'  FAILED {label} (see logs)'))

        if not options['dry_run']:
            self.stdout.write(f'Done. {sent} sent, {failed} failed.')
            if failed:
                raise CommandError('Some rows did not reach the sheet.')
