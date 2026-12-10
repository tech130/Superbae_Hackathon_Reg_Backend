# Google Sheet backup for registrations

Every registration is mirrored into
[SuperBae Creative Hackathon - Registrations](https://docs.google.com/spreadsheets/d/1f5p53jzAQrBo4eBa0CuE1DvE663k_WXx8_XW_O1FTgg/edit)
so the admin keeps the full record — participant, payment and uploaded work — even if the database
is lost.

## How it is wired

The sheet is written with the **same service account used for Google Drive**
(`superbae-hackathon@…iam.gserviceaccount.com`), which holds Editor access on it. There is no
second credential, no Apps Script and no webhook to deploy.

```
GOOGLE_SHEETS_ID=1f5p53jzAQrBo4eBa0CuE1DvE663k_WXx8_XW_O1FTgg
GOOGLE_SHEETS_CREDENTIALS=          # blank = reuse GOOGLE_DRIVE_CREDENTIALS
GOOGLE_SHEETS_CREDENTIALS_JSON=     # or paste the whole JSON here, which suits Render
```

A blank `GOOGLE_SHEETS_ID` switches the mirroring off — useful locally.

On Render, put the service account JSON in `GOOGLE_SHEETS_CREDENTIALS_JSON` (or
`GOOGLE_DRIVE_CREDENTIALS_JSON`) rather than a file path: a path points at a file that only exists
on the machine that created it.

## How it stays in sync

`registration_app/signals.py` listens for saves on `ParticipantRegistration`, `PaymentTransaction`
and `UploadedSubmission`, so registration, payment capture, confirmation and Drive upload each push
the whole row again. The write happens **after the transaction commits** — a row describing a
rolled-back registration would be worse than no row — and on a daemon thread, so a slow sheet can
never delay a checkout.

Rows are matched on the **Unique ID** column: the Registration ID, falling back to the checkout
reference before one is assigned. A registration therefore keeps one row and updates it, rather
than appending a new one every time something changes.

## Columns

The ten columns the sheet was created with keep their place and meaning:

> Registration Date · Full Name · Email Address · Phone Number · Hackathon Category · Your Role ·
> Portfolio Link · Creative Work Submission (ZIP) · Payment Status (Rs.99) · Unique ID

Eleven more were added to the right, because a backup has to carry enough to reconstruct a
registration — the payment identifiers above all, since those are what a refund or a dispute is
traced through:

> Checkout Reference · Registration Status · Amount · Razorpay Payment ID · Razorpay Order ID ·
> Payment Verified At · Files Uploaded · File Names · Drive Folder · Confirmation Email Sent ·
> Last Updated

Columns are matched **by header name**, not position, so the sheet can be reordered or have columns
of your own inserted without breaking the mirror. Renaming one of the headers above will make that
column stop filling.

## Checking and fixing

```
python manage.py sync_sheet_backup              # push every registration
python manage.py sync_sheet_backup --dry-run    # show the rows, write nothing
python manage.py sync_sheet_backup --only SBH20260001
python manage.py sync_sheet_backup --confirmed-only
```

It is safe to run as often as you like: existing rows are updated in place, never duplicated.

Failures are logged (`Sheet backup failed for …`) and never raised, so a sheet problem cannot break
a checkout. If rows stop appearing, run `sync_sheet_backup` to catch up.

The Django admin also has a **Re-send selected registrations to the backup sheet** action on the
registration list, and each registration page links to the sheet.
