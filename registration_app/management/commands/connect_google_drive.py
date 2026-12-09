import json
import os
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from registration_app.services.google_drive_service import DRIVE_SCOPES


class Command(BaseCommand):
    help = (
        'Authorize Google Drive OAuth2 for charulatha@billiontags.co, save token JSON, '
        'and ensure the "SuperBae Creative Hackathon" root folder exists.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--client-secrets',
            required=True,
            help='Path to OAuth2 Desktop Client Secrets JSON downloaded from Google Cloud Console.',
        )
        parser.add_argument(
            '--output',
            default='credentials/gdrive_oauth_token.json',
            help='Where to save the authorized OAuth2 token JSON (default: credentials/gdrive_oauth_token.json).',
        )

    def handle(self, *args, **options):
        client_secrets_path = options['client_secrets']
        if not os.path.isabs(client_secrets_path):
            client_secrets_path = os.path.join(settings.BASE_DIR, client_secrets_path)
        if not os.path.exists(client_secrets_path):
            raise CommandError(f'Client secrets JSON not found: {client_secrets_path}')

        output_rel = options['output']
        output_path = (
            output_rel
            if os.path.isabs(output_rel)
            else os.path.join(settings.BASE_DIR, output_rel)
        )
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        self.stdout.write(
            self.style.NOTICE(
                f'Opening browser for Google Drive consent (sign in with {settings.GOOGLE_DRIVE_OWNER_EMAIL})...'
            )
        )
        flow = InstalledAppFlow.from_client_secrets_file(client_secrets_path, DRIVE_SCOPES)
        creds = flow.run_local_server(port=0, access_type='offline', prompt='consent')

        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(creds.to_json())

        service = build('drive', 'v3', credentials=creds, cache_discovery=False)
        about = service.about().get(fields='user(emailAddress, displayName)').execute()
        connected_email = about.get('user', {}).get('emailAddress', 'unknown')

        root_name = getattr(settings, 'GOOGLE_DRIVE_ROOT_FOLDER_NAME', 'SuperBae Creative Hackathon')
        escaped_name = root_name.replace("'", "\\'")
        query = (
            f"name = '{escaped_name}' and "
            "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        )
        resp = service.files().list(q=query, spaces='drive', fields='files(id, name, webViewLink)').execute()
        files = resp.get('files', [])
        if files:
            folder_id = files[0]['id']
            folder_url = files[0].get('webViewLink') or f'https://drive.google.com/drive/folders/{folder_id}'
        else:
            created = (
                service.files()
                .create(
                    body={
                        'name': root_name,
                        'mimeType': 'application/vnd.google-apps.folder',
                    },
                    fields='id, webViewLink',
                )
                .execute()
            )
            folder_id = created['id']
            folder_url = created.get('webViewLink') or f'https://drive.google.com/drive/folders/{folder_id}'

        self.stdout.write(self.style.SUCCESS(f'Connected Google Drive account: {connected_email}'))
        self.stdout.write(self.style.SUCCESS(f'Token saved to: {output_path}'))
        self.stdout.write(self.style.SUCCESS(f'Root folder "{root_name}": {folder_url}'))
        self.stdout.write('')
        self.stdout.write('Add these lines to Registration_system_backend/.env:')
        self.stdout.write(f'GOOGLE_DRIVE_OWNER_EMAIL={connected_email}')
        self.stdout.write(f'GOOGLE_DRIVE_FOLDER_ID={folder_id}')
        self.stdout.write(f'GOOGLE_DRIVE_CREDENTIALS={output_rel}')
        self.stdout.write('GOOGLE_DRIVE_AUTH_MODE=oauth2')
