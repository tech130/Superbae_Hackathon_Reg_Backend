"""Mirror every registration into the Google Sheet, as a backup of the database.

The sheet is written with the same service account that handles Drive, which already holds Editor
access on it, so there is nothing extra to deploy or maintain - no Apps Script, no webhook URL, no
second secret.

Rows are matched on the "Checkout Reference" column, so a registration that changes - payment
captured, work uploaded, email sent - updates its own row instead of appending a duplicate. The
match deliberately does NOT use the Registration ID: that is only assigned at confirmation, so a
key based on it changes mid-life and the registration appends a second row the moment it is
confirmed.

Sending is always best effort. A spreadsheet that is unreachable must never fail a checkout or hold
up a confirmation email, so every call here swallows its errors and logs them.
"""
import json
import logging
import os
import threading
import time

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

# A write that is dropped is not recoverable once the host rebuilds its disk, and the Google API
# fails transiently often enough that a single attempt is the biggest avoidable cause of loss.
SEND_ATTEMPTS = 3
RETRY_DELAYS_SECONDS = (1, 3)

# Only warn once per process that mirroring is off, instead of silently skipping every save.
_UNCONFIGURED_WARNED = False

SCOPES = ['https://www.googleapis.com/auth/spreadsheets']

# The columns the sheet was created with, in their existing A-J order. These are matched by header
# text, so the sheet can be reordered by hand without breaking the mirror.
BASE_COLUMNS = [
    ('Registration Date', 'registration_date'),
    ('Full Name', 'full_name'),
    ('Email Address', 'email'),
    ('Phone Number', 'phone'),
    ('Hackathon Category', 'category'),
    ('Your Role', 'role'),
    ('Portfolio Link', 'portfolio_url'),
    ('Creative Work Submission (ZIP)', 'submission_link'),
    ('Payment Status (Rs.99)', 'payment_status'),
    ('Unique ID', 'key'),
]

# Added to the right of the originals. This is a backup of the database, so it has to carry enough
# to reconstruct a registration - the payment identifiers above all, since those are what a refund
# or a dispute is traced through.
EXTRA_COLUMNS = [
    ('Checkout Reference', 'checkout_reference'),
    ('Registration Status', 'registration_status'),
    ('Amount', 'amount'),
    ('Razorpay Payment ID', 'razorpay_payment_id'),
    ('Razorpay Order ID', 'razorpay_order_id'),
    ('Payment Verified At', 'payment_verified_at'),
    ('Files Uploaded', 'files_uploaded'),
    ('File Names', 'file_names'),
    ('Drive Folder', 'drive_folder_url'),
    ('Confirmation Email Sent', 'confirmation_email_sent'),
    ('Last Updated', 'updated_at'),
]

# Everything is written RAW rather than USER_ENTERED. This is a backup, so a value must land in the
# sheet exactly as the database holds it: USER_ENTERED lets Sheets reinterpret, which turned the
# timestamps into date serial numbers like 46366.27986 and would happily mangle a phone number with
# a leading zero into an integer.
ALL_COLUMNS = BASE_COLUMNS + EXTRA_COLUMNS
KEY_HEADER = 'Checkout Reference'

_LOCK = threading.Lock()


def configured() -> bool:
    return bool(_sheet_id() and _credentials_available())


def _sheet_id() -> str:
    return getattr(settings, 'GOOGLE_SHEETS_ID', '').strip()


def _credentials_info() -> dict:
    """The service account, from a JSON string (handy on Render) or a file path."""
    raw = (getattr(settings, 'GOOGLE_SHEETS_CREDENTIALS_JSON', '').strip()
           or getattr(settings, 'GOOGLE_DRIVE_CREDENTIALS_JSON', '').strip())
    if raw:
        return json.loads(raw)

    path = (getattr(settings, 'GOOGLE_SHEETS_CREDENTIALS', '').strip()
            or getattr(settings, 'GOOGLE_DRIVE_CREDENTIALS', '').strip())
    if path:
        if not os.path.isabs(path):
            path = os.path.join(str(settings.BASE_DIR), path)
        if os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                return json.load(handle)
    return {}


def _credentials_available() -> bool:
    try:
        return bool(_credentials_info())
    except (OSError, ValueError):
        return False


def _service():
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build

    info = _credentials_info()
    if info.get('type') != 'service_account':
        raise RuntimeError(
            'Google Sheets needs service account credentials; the configured file is not one.'
        )
    credentials = Credentials.from_service_account_info(info, scopes=SCOPES)
    return build('sheets', 'v4', credentials=credentials, cache_discovery=False)


def build_row(registration) -> dict:
    """Everything worth keeping if the database is lost, flattened into one row."""
    payment = registration.payments.filter(payment_status='CAPTURED') \
        .order_by('-verified_at', '-created_at').first()
    if payment is None:
        payment = registration.payments.order_by('-created_at').first()

    submissions = list(registration.submissions.all())
    uploaded = [s for s in submissions if getattr(s, 'google_drive_file_id', '')]

    def when(value):
        return value.strftime('%Y-%m-%d %H:%M') if value else ''

    # What a judge actually needs: a link that downloads the entry. A participant may hand in more
    # than one file, so every one gets a link, on its own line. Drive is preferred once the file is
    # there - it is the durable copy - but a file that has not reached Drive still gets a working
    # link straight to this server, so the cell is never a dead end.
    from registration_app import downloads

    links = []
    for sub in submissions:
        if sub.google_drive_file_url:
            link = sub.google_drive_file_url
        elif sub.staged_file:
            link = downloads.absolute_url_for(sub)
        else:
            continue
        # Drive stores one copy of identical content, so two submissions of the same file
        # share a link. Printing it twice would just look like a mistake in the sheet.
        if link not in links:
            links.append(link)
    submission_link = '\n'.join(links) or registration.google_drive_folder_url or ''

    status = getattr(payment, 'payment_status', '') or 'PENDING'
    return {
        # Shown to humans: the official ID once it exists, the reference until then.
        'key': registration.registration_id or registration.checkout_reference,
        'registration_date': when(registration.registration_date),
        'full_name': registration.full_name,
        'email': registration.email,
        'phone': registration.phone,
        'category': registration.category,
        'role': registration.role,
        'portfolio_url': registration.portfolio_url or '',
        'submission_link': submission_link,
        'payment_status': 'Paid' if status == 'CAPTURED' else status.title(),
        'checkout_reference': registration.checkout_reference,
        'registration_status': registration.registration_status,
        'amount': str(getattr(payment, 'amount', '') or ''),
        'razorpay_payment_id': getattr(payment, 'razorpay_payment_id', '') or '',
        'razorpay_order_id': getattr(payment, 'razorpay_order_id', '') or '',
        'payment_verified_at': when(getattr(payment, 'verified_at', None)),
        'files_uploaded': str(len(uploaded)),
        'file_names': ', '.join(s.original_file_name for s in submissions),
        'drive_folder_url': registration.google_drive_folder_url or '',
        'confirmation_email_sent': 'Yes' if registration.confirmation_email_sent else 'No',
        'updated_at': when(registration.updated_at),
    }


def _ensure_headers(service, sheet_id: str) -> list:
    """Return the sheet's header row, adding any of our columns it does not have yet.

    Columns are matched by name rather than position so that the sheet can be rearranged by hand -
    and so the ten columns it was created with keep their place.
    """
    current = service.spreadsheets().values().get(
        spreadsheetId=sheet_id, range='A1:ZZ1',
    ).execute().get('values', [[]])
    headers = list(current[0]) if current else []

    missing = [name for name, _ in ALL_COLUMNS if name not in headers]
    if missing:
        headers = headers + missing
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range='A1',
            valueInputOption='RAW',
            body={'values': [headers]},
        ).execute()
        logger.info('Sheet headers extended with: %s', ', '.join(missing))
    return headers


def _column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    letters = ''
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _write_row(row: dict, key: str) -> None:
    """Upsert one row. Raises on failure so the caller can decide whether to retry."""
    # Two registrations finishing at the same moment would otherwise read the same row count
    # and write over each other.
    with _LOCK:
        service = _service()
        sheet_id = _sheet_id()
        headers = _ensure_headers(service, sheet_id)

        by_field = dict(ALL_COLUMNS)
        values = [row.get(by_field.get(header, ''), '') for header in headers]

        key_index = headers.index(KEY_HEADER)
        key_column = _column_letter(key_index)
        existing = service.spreadsheets().values().get(
            spreadsheetId=sheet_id,
            range=f'{key_column}2:{key_column}',
        ).execute().get('values', [])

        row_number = 0
        for offset, cell in enumerate(existing):
            if cell and str(cell[0]).strip() == key:
                row_number = offset + 2
                break

        last_column = _column_letter(len(headers) - 1)
        if row_number:
            service.spreadsheets().values().update(
                spreadsheetId=sheet_id,
                range=f'A{row_number}:{last_column}{row_number}',
                valueInputOption='RAW',
                body={'values': [values]},
            ).execute()
            logger.info('Sheet backup updated %s (row %s)', key, row_number)
        else:
            service.spreadsheets().values().append(
                spreadsheetId=sheet_id,
                range=f'A1:{last_column}1',
                valueInputOption='RAW',
                insertDataOption='INSERT_ROWS',
                body={'values': [values]},
            ).execute()
            logger.info('Sheet backup appended %s', key)


def _record_outcome(registration, error: str) -> None:
    """Store whether this registration reached the sheet, so a miss can be seen and replayed.

    Guarded in its own try: the backup must never raise into a checkout or a webhook, and that
    includes the bookkeeping about the backup.
    """
    try:
        registration.last_sheet_error = error
        fields = ['last_sheet_error', 'updated_at']
        if not error:
            registration.sheet_synced_at = timezone.now()
            fields.append('sheet_synced_at')
        registration.save(update_fields=fields)
    except Exception:
        logger.exception('Could not record the sheet backup outcome for %s',
                         getattr(registration, 'checkout_reference', '?'))


def send(registration) -> bool:
    """Write one registration to the sheet. Returns True when the row was written.

    Retries a few times before giving up: the sheet outlives the database on a host that
    rebuilds its disk, so a row dropped here cannot be recovered later.

    Never raises: the caller is a checkout or a webhook, and neither may fail because a spreadsheet
    is unreachable.
    """
    global _UNCONFIGURED_WARNED

    if not configured():
        if not _UNCONFIGURED_WARNED:
            _UNCONFIGURED_WARNED = True
            logger.warning(
                'Sheet backup is OFF: GOOGLE_SHEETS_ID or the Google credentials are missing, so '
                'no registration will be mirrored. Set GOOGLE_SHEETS_ID and either '
                'GOOGLE_DRIVE_CREDENTIALS_JSON (the file contents) or GOOGLE_DRIVE_CREDENTIALS '
                '(a path that exists on this host).'
            )
        return False

    row = build_row(registration)
    # The value the existing row is found by. Stable for the life of the registration.
    key = row['checkout_reference']
    if not key:
        return False

    last_error = ''
    for attempt in range(1, SEND_ATTEMPTS + 1):
        try:
            _write_row(row, key)
            _record_outcome(registration, '')
            return True
        except Exception as exc:
            last_error = f'{type(exc).__name__}: {exc}'
            if attempt < SEND_ATTEMPTS:
                logger.warning('Sheet backup attempt %s/%s failed for %s: %s',
                               attempt, SEND_ATTEMPTS, key, last_error)
                time.sleep(RETRY_DELAYS_SECONDS[min(attempt - 1, len(RETRY_DELAYS_SECONDS) - 1)])
            else:
                logger.exception('Sheet backup failed for %s after %s attempts', key, SEND_ATTEMPTS)

    _record_outcome(registration, last_error)
    return False


def find_row(key: str) -> dict:
    """Return one registration's values from the sheet, keyed by Checkout Reference.

    The sheet outlives the database on a host that rebuilds its disk, so this is how a
    participant whose row is gone from the database can still be recognised by their link.
    Returns {} when the sheet is off, unreachable, or has no such row - never raises.
    """
    key = (key or '').strip()
    if not key or not configured():
        return {}

    try:
        service = _service()
        sheet_id = _sheet_id()
        grid = service.spreadsheets().values().get(
            spreadsheetId=sheet_id, range='A1:ZZ',
        ).execute().get('values', [])
    except Exception:
        logger.exception('Could not read the backup sheet looking for %s', key)
        return {}

    if len(grid) < 2:
        return {}

    headers = grid[0]
    if KEY_HEADER not in headers:
        return {}
    key_index = headers.index(KEY_HEADER)
    by_header = {header: field for header, field in ALL_COLUMNS}

    for row in grid[1:]:
        if key_index >= len(row) or str(row[key_index]).strip() != key:
            continue
        found = {}
        for index, header in enumerate(headers):
            field = by_header.get(header)
            if field:
                found[field] = str(row[index]).strip() if index < len(row) else ''
        return found
    return {}


def send_async(registration) -> None:
    """Write on a background thread so a slow sheet never delays a response."""
    if not configured():
        return
    threading.Thread(target=send, args=(registration,), daemon=True).start()
