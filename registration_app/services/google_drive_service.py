import json
import logging
import mimetypes
import os
from typing import Tuple

from django.conf import settings
from django.utils import timezone
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from registration_app.models import ParticipantRegistration, UploadedSubmission

logger = logging.getLogger(__name__)

DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive']


class GoogleDriveIntegrationError(Exception):
    """Raised when Google Drive authentication, folder creation, or file upload fails."""


class GoogleDriveService:
    """
    Google Drive API v3 integration for SuperBae Creative Hackathon.

    Intended Drive owner/account: charulatha@billiontags.co
    Supports both:
      1. OAuth2 Authorized User credentials (recommended for personal/standard Workspace My Drive
         owned by charulatha@billiontags.co, since user credentials carry Drive storage quota).
      2. Service Account credentials (for Google Workspace Shared Drives or folders shared with
         the service account email; note that Google Service Accounts do not have personal My Drive
         storage quota on consumer Gmail accounts).
    """

    def __init__(self):
        self._service = None

    def _load_credential_info(self) -> dict:
        raw_json = getattr(settings, 'GOOGLE_DRIVE_CREDENTIALS_JSON', '')
        cred_path = getattr(settings, 'GOOGLE_DRIVE_CREDENTIALS', '')

        if raw_json:
            try:
                return json.loads(raw_json)
            except json.JSONDecodeError as exc:
                raise GoogleDriveIntegrationError(
                    f'GOOGLE_DRIVE_CREDENTIALS_JSON is invalid JSON: {exc}'
                ) from exc

        if cred_path:
            resolved_path = cred_path
            if not os.path.isabs(resolved_path):
                resolved_path = os.path.join(settings.BASE_DIR, resolved_path)
            if not os.path.exists(resolved_path):
                raise GoogleDriveIntegrationError(
                    f'Google Drive credentials file not found at configured path: {resolved_path}'
                )
            try:
                with open(resolved_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError) as exc:
                raise GoogleDriveIntegrationError(
                    f'Unable to read Google Drive credentials file: {exc}'
                ) from exc

        raise GoogleDriveIntegrationError(
            'Google Drive credentials are not configured. Set GOOGLE_DRIVE_CREDENTIALS or '
            'GOOGLE_DRIVE_CREDENTIALS_JSON in backend .env.'
        )

    def _build_credentials(self):
        info = self._load_credential_info()
        auth_mode = getattr(settings, 'GOOGLE_DRIVE_AUTH_MODE', 'auto')

        is_service_account = info.get('type') == 'service_account'
        is_oauth_user = 'refresh_token' in info and 'client_id' in info and 'client_secret' in info

        if auth_mode == 'service_account' or (auth_mode == 'auto' and is_service_account):
            return service_account.Credentials.from_service_account_info(
                info, scopes=DRIVE_SCOPES
            )

        if auth_mode == 'oauth2' or (auth_mode == 'auto' and is_oauth_user):
            creds = Credentials.from_authorized_user_info(info, scopes=DRIVE_SCOPES)
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
            return creds

        raise GoogleDriveIntegrationError(
            'Unsupported Google Drive credential format. Provide either a Service Account JSON '
            'or an OAuth2 authorized user JSON containing refresh_token, client_id, and client_secret.'
        )

    def get_client(self):
        if self._service is None:
            creds = self._build_credentials()
            self._service = build('drive', 'v3', credentials=creds, cache_discovery=False)
        return self._service

    @staticmethod
    def _escape_drive_query(value: str) -> str:
        return value.replace('\\', '\\\\').replace("'", "\\'")

    def ensure_root_folder(self) -> str:
        """
        Returns the Google Drive folder ID for 'SuperBae Creative Hackathon'.
        Uses GOOGLE_DRIVE_FOLDER_ID if configured, or finds/creates the root folder.
        """
        service = self.get_client()
        configured_id = getattr(settings, 'GOOGLE_DRIVE_FOLDER_ID', '').strip()
        if configured_id:
            try:
                folder = (
                    service.files()
                    .get(
                        fileId=configured_id,
                        fields='id, name, mimeType, trashed',
                        supportsAllDrives=True,
                    )
                    .execute()
                )
                if folder.get('trashed'):
                    raise GoogleDriveIntegrationError(
                        f'Configured GOOGLE_DRIVE_FOLDER_ID ({configured_id}) is in trash.'
                    )
                if folder.get('mimeType') != 'application/vnd.google-apps.folder':
                    raise GoogleDriveIntegrationError(
                        f'Configured GOOGLE_DRIVE_FOLDER_ID ({configured_id}) is not a folder.'
                    )
                return folder['id']
            except HttpError as exc:
                raise GoogleDriveIntegrationError(
                    f'Cannot access GOOGLE_DRIVE_FOLDER_ID={configured_id}. '
                    f'Ensure the folder exists and is shared with the configured credentials '
                    f'(Intended Drive owner: {settings.GOOGLE_DRIVE_OWNER_EMAIL}). Details: {exc}'
                ) from exc

        root_name = getattr(settings, 'GOOGLE_DRIVE_ROOT_FOLDER_NAME', 'SuperBae Creative Hackathon')
        escaped_name = self._escape_drive_query(root_name)
        query = (
            f"name = '{escaped_name}' and "
            "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        )
        try:
            resp = (
                service.files()
                .list(
                    q=query,
                    spaces='drive',
                    fields='files(id, name)',
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    pageSize=5,
                )
                .execute()
            )
            files = resp.get('files', [])
            if files:
                return files[0]['id']

            created = (
                service.files()
                .create(
                    body={
                        'name': root_name,
                        'mimeType': 'application/vnd.google-apps.folder',
                    },
                    fields='id',
                    supportsAllDrives=True,
                )
                .execute()
            )
            return created['id']
        except HttpError as exc:
            raise GoogleDriveIntegrationError(f'Failed to resolve root Drive folder: {exc}') from exc

    def ensure_participant_folder(self, registration: ParticipantRegistration) -> Tuple[str, str]:
        """
        Idempotently gets or creates ParticipantName_Category folder inside the hackathon root folder.
        Returns (folder_id, folder_url).
        """
        if registration.google_drive_folder_id and registration.google_drive_folder_url:
            return registration.google_drive_folder_id, registration.google_drive_folder_url

        service = self.get_client()
        root_folder_id = self.ensure_root_folder()
        folder_name = registration.drive_folder_name
        escaped_name = self._escape_drive_query(folder_name)

        query = (
            f"name = '{escaped_name}' and "
            f"'{root_folder_id}' in parents and "
            "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        )
        try:
            resp = (
                service.files()
                .list(
                    q=query,
                    spaces='drive',
                    fields='files(id, name, webViewLink, appProperties)',
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    pageSize=10,
                )
                .execute()
            )
            existing = resp.get('files', [])
            ref_code = registration.registration_id or registration.checkout_reference
            # Prefer exact reference match if multiple participants share a name & category
            matched = None
            for f in existing:
                props = f.get('appProperties') or {}
                if (
                    (registration.registration_id and props.get('registration_id') == registration.registration_id)
                    or props.get('checkout_reference') == registration.checkout_reference
                ):
                    matched = f
                    break
            if matched is None and existing:
                # Reuse existing ParticipantName_Category folder if none has conflicting owner
                first_props = existing[0].get('appProperties') or {}
                if not first_props.get('registration_id') and not first_props.get('checkout_reference'):
                    matched = existing[0]
                else:
                    # Disambiguate if another distinct participant already owns ParticipantName_Category
                    folder_name = f'{folder_name}_{ref_code}'

            if matched:
                folder_id = matched['id']
                folder_url = matched.get('webViewLink') or f'https://drive.google.com/drive/folders/{folder_id}'
            else:
                created = (
                    service.files()
                    .create(
                        body={
                            'name': folder_name,
                            'mimeType': 'application/vnd.google-apps.folder',
                            'parents': [root_folder_id],
                            'appProperties': {
                                'checkout_reference': registration.checkout_reference,
                                'registration_id': registration.registration_id or '',
                                'category': registration.category,
                            },
                        },
                        fields='id, webViewLink',
                        supportsAllDrives=True,
                    )
                    .execute()
                )
                folder_id = created['id']
                folder_url = created.get('webViewLink') or f'https://drive.google.com/drive/folders/{folder_id}'

            registration.google_drive_folder_id = folder_id
            registration.google_drive_folder_url = folder_url
            registration.save(update_fields=['google_drive_folder_id', 'google_drive_folder_url', 'updated_at'])
            return folder_id, folder_url
        except HttpError as exc:
            raise GoogleDriveIntegrationError(
                f'Failed to create/locate participant folder "{folder_name}": {exc}'
            ) from exc

    def upload_submission_file(
        self,
        registration: ParticipantRegistration,
        submission: UploadedSubmission,
    ) -> UploadedSubmission:
        """
        Idempotently uploads a staged submission file into the participant's Google Drive folder.
        """
        if submission.upload_status == UploadedSubmission.UPLOAD_UPLOADED and submission.google_drive_file_id:
            return submission

        if not submission.staged_file or not os.path.exists(submission.staged_file.path):
            error_msg = f'Staged local file missing for submission {submission.id}: {submission.original_file_name}'
            submission.upload_status = UploadedSubmission.UPLOAD_FAILED
            submission.retry_count += 1
            submission.last_error = error_msg
            submission.save(update_fields=['upload_status', 'retry_count', 'last_error', 'updated_at'])
            raise GoogleDriveIntegrationError(error_msg)

        submission.upload_status = UploadedSubmission.UPLOAD_UPLOADING
        submission.save(update_fields=['upload_status', 'updated_at'])

        try:
            service = self.get_client()
            folder_id, _ = self.ensure_participant_folder(registration)

            # Deduplicate against already-uploaded files for this submission ID
            escaped_name = self._escape_drive_query(submission.original_file_name)
            dup_query = (
                f"name = '{escaped_name}' and "
                f"'{folder_id}' in parents and "
                "trashed = false"
            )
            existing_files = (
                service.files()
                .list(
                    q=dup_query,
                    spaces='drive',
                    fields='files(id, name, webViewLink, appProperties)',
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    pageSize=10,
                )
                .execute()
                .get('files', [])
            )
            for existing_file in existing_files:
                props = existing_file.get('appProperties') or {}
                if props.get('submission_id') == str(submission.id) or (
                    props.get('file_sha256') and props.get('file_sha256') == submission.file_sha256
                ):
                    submission.google_drive_file_id = existing_file['id']
                    submission.google_drive_file_url = (
                        existing_file.get('webViewLink')
                        or f'https://drive.google.com/file/d/{existing_file["id"]}/view'
                    )
                    submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
                    submission.last_error = ''
                    submission.uploaded_at = timezone.now()
                    submission.save(
                        update_fields=[
                            'google_drive_file_id',
                            'google_drive_file_url',
                            'upload_status',
                            'last_error',
                            'uploaded_at',
                            'updated_at',
                        ]
                    )
                    return submission

            mime_type = submission.file_type or mimetypes.guess_type(submission.original_file_name)[0] or 'application/octet-stream'
            file_size = submission.file_size or os.path.getsize(submission.staged_file.path)
            # Single-request upload when <= 5 MB avoids extra resumable-session round trip
            use_resumable = file_size > (5 * 1024 * 1024)
            media = MediaFileUpload(
                submission.staged_file.path,
                mimetype=mime_type,
                resumable=use_resumable,
                chunksize=10 * 1024 * 1024 if use_resumable else -1,
            )
            uploaded = (
                service.files()
                .create(
                    body={
                        'name': submission.original_file_name,
                        'parents': [folder_id],
                        'appProperties': {
                            'checkout_reference': registration.checkout_reference,
                            'registration_id': registration.registration_id or '',
                            'submission_id': str(submission.id),
                            'file_sha256': submission.file_sha256 or '',
                        },
                    },
                    media_body=media,
                    fields='id, webViewLink',
                    supportsAllDrives=True,
                )
                .execute()
            )
            file_id = uploaded['id']
            file_url = uploaded.get('webViewLink') or f'https://drive.google.com/file/d/{file_id}/view'

            submission.google_drive_file_id = file_id
            submission.google_drive_file_url = file_url
            submission.upload_status = UploadedSubmission.UPLOAD_UPLOADED
            submission.last_error = ''
            submission.uploaded_at = timezone.now()
            submission.save(
                update_fields=[
                    'google_drive_file_id',
                    'google_drive_file_url',
                    'upload_status',
                    'last_error',
                    'uploaded_at',
                    'updated_at',
                ]
            )
            logger.info(
                'Uploaded submission %s for %s to Google Drive (file_id=%s)',
                submission.original_file_name,
                registration.registration_id,
                file_id,
            )
            return submission
        except Exception as exc:
            submission.upload_status = UploadedSubmission.UPLOAD_FAILED
            submission.retry_count += 1
            submission.last_error = str(exc)
            submission.save(update_fields=['upload_status', 'retry_count', 'last_error', 'updated_at'])
            logger.exception(
                'Google Drive upload failed for %s (%s): %s',
                registration.registration_id,
                submission.original_file_name,
                exc,
            )
            if isinstance(exc, GoogleDriveIntegrationError):
                raise
            raise GoogleDriveIntegrationError(f'Google Drive upload failed: {exc}') from exc
