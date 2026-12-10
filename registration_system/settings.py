"""
Django settings for registration_system project.

Configured via environment variables loaded from .env for SuperBae Creative Hackathon.
"""

import os
import sys
from pathlib import Path
from dotenv import load_dotenv
import dj_database_url

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env file if present (override=True so updated .env values replace inherited shell/reloader env vars)
load_dotenv(BASE_DIR / '.env', override=True)


def get_bool_env(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')


def get_list_env(name: str, default: str = '') -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(',') if item.strip()]


# Core Security
SECRET_KEY = os.getenv(
    'SECRET_KEY',
    'django-insecure-change-me-in-production-superbae-hackathon-2026',
)
DEBUG = get_bool_env('DEBUG', True)
# ALLOWED_HOSTS = get_list_env('ALLOWED_HOSTS', 'localhost,127.0.0.1')
ALLOWED_HOSTS = get_list_env(
    'ALLOWED_HOSTS',
    'localhost,127.0.0.1,superbae-hackathon-registration-form.onrender.com'
)

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Third-party apps
    'corsheaders',
    'rest_framework',
    'rest_framework.authtoken',
    # Local apps
    'registration_app',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'registration_system.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'registration_system.wsgi.application'

# Database
DEFAULT_SQLITE_URL = f"sqlite:///{(BASE_DIR / 'db.sqlite3').as_posix()}"
DATABASES = {
    'default': dj_database_url.config(
        default=os.getenv('DATABASE_URL', DEFAULT_SQLITE_URL),
        # Persistent connections, but verified before reuse. Managed Postgres closes idle
        # connections from its own side, and without the health check Django hands a dead one
        # to the next request: the first hit after a quiet spell fails with "server closed the
        # connection unexpectedly" even though nothing is wrong.
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

# Static & Media files
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# CORS & CSRF Configuration
CORS_ALLOWED_ORIGINS = get_list_env(
    'CORS_ALLOWED_ORIGINS',
    'http://localhost:5173,http://127.0.0.1:5173',
)
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = get_list_env(
    'CSRF_TRUSTED_ORIGINS',
    'http://localhost:5173,http://127.0.0.1:5173',
)
FRONTEND_BASE_URL = os.getenv('FRONTEND_BASE_URL', 'http://localhost:5173').rstrip('/')
# This server's own public address. Used to build absolute download links for uploaded entries, so
# they can be clicked from the backup spreadsheet, where a relative path means nothing.
BACKEND_BASE_URL = os.getenv('BACKEND_BASE_URL', 'http://127.0.0.1:8000').rstrip('/')

# Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.TokenAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 15,
    'EXCEPTION_HANDLER': 'rest_framework.views.exception_handler',
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.ScopedRateThrottle',
    ],
    # Only views that set throttle_scope are limited, and only on the methods they choose to
    # throttle. Admin signup is guessable by brute force otherwise: the signup code is short enough
    # to try repeatedly if nothing slows that down. Loose enough that mistyping the code a few
    # times does not lock the real admin out for an hour.
    'DEFAULT_THROTTLE_RATES': {
        'admin_signup': os.getenv('ADMIN_SIGNUP_RATE', '20/hour'),
    },
}

# Hackathon Business Constants
HACKATHON_EVENT_NAME = 'SuperBae Creative Hackathon'
HACKATHON_FEE_INR = int(os.getenv('HACKATHON_FEE_INR', '99'))
HACKATHON_FEE_PAISE = HACKATHON_FEE_INR * 100
HACKATHON_CASH_PRIZE_INR = 5000
WHATSAPP_GROUP_INVITE_URL = os.getenv(
    'WHATSAPP_GROUP_INVITE_URL',
    'https://chat.whatsapp.com/GG06UOdGktZEJAY1vS9qHe?s=sh&p=a&iam=2',
).strip()

# Razorpay Configuration
RAZORPAY_KEY_ID = os.getenv('RAZORPAY_KEY_ID', '').strip()
RAZORPAY_KEY_SECRET = os.getenv('RAZORPAY_KEY_SECRET', '').strip()
RAZORPAY_PAYMENT_LINK = os.getenv(
    'RAZORPAY_PAYMENT_LINK',
    'https://rzp.io/rzp/R2TCWsxu',
).strip()
RAZORPAY_WEBHOOK_SECRET = os.getenv('RAZORPAY_WEBHOOK_SECRET', '').strip()
# When true, always hand out RAZORPAY_PAYMENT_LINK instead of creating a per-registration
# Razorpay Payment Link. Static pages carry no per-payment reference_id, so webhooks cannot
# be matched to a registration automatically and payments must be confirmed by hand.
RAZORPAY_FORCE_STATIC_LINK = get_bool_env('RAZORPAY_FORCE_STATIC_LINK', False)

# Google Drive API Configuration
GOOGLE_DRIVE_OWNER_EMAIL = os.getenv('GOOGLE_DRIVE_OWNER_EMAIL', 'charulatha@billiontags.co').strip()
GOOGLE_DRIVE_ROOT_FOLDER_NAME = os.getenv('GOOGLE_DRIVE_ROOT_FOLDER_NAME', 'SuperBae Creative Hackathon').strip()
GOOGLE_DRIVE_FOLDER_ID = os.getenv('GOOGLE_DRIVE_FOLDER_ID', '').strip()
GOOGLE_DRIVE_CREDENTIALS = os.getenv('GOOGLE_DRIVE_CREDENTIALS', '').strip()
GOOGLE_DRIVE_CREDENTIALS_JSON = os.getenv('GOOGLE_DRIVE_CREDENTIALS_JSON', '').strip()
GOOGLE_DRIVE_AUTH_MODE = os.getenv('GOOGLE_DRIVE_AUTH_MODE', 'auto').strip().lower()

# Where the confirmation email sends a participant to hand in their work. Leave this BLANK: the
# email then links to our own upload page (/upload/<checkout reference>), which asks for nothing but
# the file - no Google account, no sign-in, and no sight of anyone else's entry. A Drive folder link
# cannot do that, which is why it was replaced; see docs/participant_upload_link.md.
# Set it only to override that page with something else, such as a Google Form.
HACKATHON_SUBMISSION_UPLOAD_URL = os.getenv('HACKATHON_SUBMISSION_UPLOAD_URL', '').strip()

# Whether the registration form still demands a file. Off by default now that the work is uploaded
# after payment; set it to 1 to go back to attaching the file at registration time.
REQUIRE_SUBMISSION_FILE = os.getenv('REQUIRE_SUBMISSION_FILE', '0').strip().lower() in ('1', 'true', 'yes')

# The upload link in the confirmation email is unauthenticated - a participant arriving from their
# inbox has no account to sign in to - so the number of files one registration can accumulate is
# capped instead.
MAX_SUBMISSIONS_PER_REGISTRATION = int(os.getenv('MAX_SUBMISSIONS_PER_REGISTRATION', '10'))

# Google Sheet backup. Every registration is mirrored into a spreadsheet so that the admin still has
# the full record - participant, payment and upload - if the database is ever lost. It is written
# with the same service account used for Drive, which holds Editor access on the sheet, so there is
# no second credential and nothing extra to deploy. Blank sheet ID switches the mirroring off.
GOOGLE_SHEETS_ID = os.getenv('GOOGLE_SHEETS_ID', '').strip()
# The test suite creates registrations, and the post_save signals would mirror every one of them
# into the real spreadsheet. Blanking the id here keeps the backup off during tests without
# anyone having to remember a flag.
if 'test' in sys.argv:
    GOOGLE_SHEETS_ID = ''
# Optional: fall back to the Drive credentials when these are blank, which is the normal setup.
GOOGLE_SHEETS_CREDENTIALS = os.getenv('GOOGLE_SHEETS_CREDENTIALS', '').strip()
GOOGLE_SHEETS_CREDENTIALS_JSON = os.getenv('GOOGLE_SHEETS_CREDENTIALS_JSON', '').strip()
SHEET_BACKUP_SHEET_URL = os.getenv(
    'SHEET_BACKUP_SHEET_URL',
    f'https://docs.google.com/spreadsheets/d/{GOOGLE_SHEETS_ID}/edit' if GOOGLE_SHEETS_ID else '',
).strip()

# Admin signup. The /admin/signup page creates a FULL-ACCESS administrator, who can read every
# participant's name, email, phone and payment identifiers. The page is necessarily open to
# unauthenticated visitors - the first administrator has nobody to sign in as - so this code is what
# stops a stranger who finds the URL from granting themselves that access. Blank = signup refused.
ADMIN_SIGNUP_CODE = os.getenv('ADMIN_SIGNUP_CODE', '').strip()

# Email / SMTP Configuration
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_USE_TLS = get_bool_env('EMAIL_USE_TLS', True)
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
# smtplib blocks forever without this, so a host that silently drops SMTP traffic hangs the
# worker until gunicorn kills it: the admin resend returned HTTP 500 and last_email_error was
# never written, hiding the cause. A bounded timeout turns that into a recorded failure.
EMAIL_TIMEOUT = int(os.getenv('EMAIL_TIMEOUT', '15'))
# Render blocks outbound SMTP ports on free web services, so smtp.EmailBackend times out
# there however correct the Gmail credentials are. Set
#   EMAIL_BACKEND=registration_app.email_backends.BrevoAPIBackend
# together with BREVO_API_KEY to send over HTTPS (port 443) instead.
BREVO_API_KEY = os.getenv('BREVO_API_KEY', '').strip()
DEFAULT_FROM_EMAIL = os.getenv(
    'DEFAULT_FROM_EMAIL',
    'SuperBae Creative Hackathon <noreply@superbae.in>',
)

# File Upload Security
MAX_UPLOAD_SIZE_MB = int(os.getenv('MAX_UPLOAD_SIZE_MB', '25'))
MAX_UPLOAD_SIZE_BYTES = MAX_UPLOAD_SIZE_MB * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_SIZE_BYTES + (2 * 1024 * 1024)
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

# What a participant may hand in. .docx is accepted alongside .doc because every current
# version of Word saves as .docx, and a entrant told to submit "a doc" will produce one.
ALLOWED_UPLOAD_EXTENSIONS = {
    '.zip',
    '.pdf',
    '.doc',
    '.docx',
}

# Logging
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name}: {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'registration_app': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}
