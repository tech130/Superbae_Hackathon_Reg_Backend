# How participants hand in their work

The confirmation email links to **our own upload page** — `/upload/<checkout reference>` on the
hackathon site. The participant sees one file box and a Submit button. No Google account, no
sign-in, and no sight of anyone else's entry. The file goes to our server, which forwards it to
Google Drive.

## Why not a Drive folder link

A Drive folder shared by link has only two settings, and neither is what we need:

- **Viewer** — participants can see and download every other entry, and cannot upload.
- **Editor** — participants can upload, but they can also open, download, rename and **delete
  everybody else's work**. One careless person wipes the competition.

There is no "upload only" setting on a folder link. That is why the old link kept showing
*"You need access"* — the folder is Restricted, and making it un-Restricted would have meant handing
every participant edit rights over every entry.

## How it works

| Piece | Where |
|---|---|
| The page | `superbae-hackathon/src/pages/UploadPage.tsx`, route `/upload/:registrationId` |
| The endpoint | `POST /api/registrations/<reference>/upload/` |
| The email link | `EmailService.submission_upload_url()` |

The link carries the checkout reference, so there is nothing to log in to — the person arriving from
their inbox has no account. Because that makes the endpoint unauthenticated, the number of files one
registration can accumulate is capped by `MAX_SUBMISSIONS_PER_REGISTRATION` (default 10).

Once payment is captured, an upload is pushed to Drive immediately. **If Drive is unreachable the
file is still saved** and the participant is told their work arrived; the admin's *retry Drive
upload* action picks it up later. An upload is never lost because Google was having a bad day.

Uploads from people who have **not** paid are staged on our side but never sent to Drive.

## Settings

```
FRONTEND_BASE_URL=https://hackathon.superbae.co   # must be the live site, or emails link to localhost
HACKATHON_SUBMISSION_UPLOAD_URL=                  # blank = use our upload page
MAX_SUBMISSIONS_PER_REGISTRATION=10
```

Setting `HACKATHON_SUBMISSION_UPLOAD_URL` overrides the page with any URL — a Google Form, for
instance — without a code change.

## Google Drive setup

Uploads go into a **Shared Drive**, not an ordinary folder:

```
GOOGLE_DRIVE_AUTH_MODE=service_account
GOOGLE_DRIVE_CREDENTIALS=gdrive_service_account.json
GOOGLE_DRIVE_FOLDER_ID=1XDkMrnRTLMjPXvJPJCdfrYhyCuHotP0o
```

The service account `superbae-hackathon@…iam.gserviceaccount.com` is a **Content manager** on the
Shared Drive "SuperBae Hackathon".

It has to be a Shared Drive. A service account has a Drive storage quota of **0 bytes**, so it
cannot own files in anyone's My Drive: sharing an ordinary folder with it gets as far as
`storageQuotaExceeded`. In a Shared Drive the files belong to the drive, so the quota never applies.
Before this was understood the folder ID pointed at a My Drive folder, and every upload failed with
`File not found` - which is what Drive says about a folder that is not shared with you.

Check the connection at any time with:

```
python manage.py connect_google_drive
```

Identical files are stored once: the upload deduplicates on SHA-256, so a participant who submits
the same bytes twice gets one Drive file and two submission records.

## Download links that do not need Drive

Every uploaded file also has a signed link straight to this server
(`/api/submissions/<id>/download/?t=…`), used in the admin panel and in the backup sheet whenever a
file has not reached Drive - because it is still queued, or because the participant has not paid, or
because Drive is misconfigured. The link needs no login, so it can be clicked out of a spreadsheet
cell, and the HMAC in it cannot be edited to reach another participant's file.

```
BACKEND_BASE_URL=https://<this api's public address>
```

**This must be set on Render.** It defaults to `http://127.0.0.1:8000`, which means something only
on the machine running the server.

Note that Render's filesystem is wiped on every deploy, so these server-side copies are not an
archive - Drive is. The links exist so that nothing is ever unreachable in the meantime.

## Seeing the uploads

The Django admin's registration list has a **Drive** column linking to the folder, and each
registration's page lists the folder plus every uploaded file under **Drive links**. The same links
are mirrored into the backup spreadsheet — see [google_sheet_backup.md](google_sheet_backup.md).
