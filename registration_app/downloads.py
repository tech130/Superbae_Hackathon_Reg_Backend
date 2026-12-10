"""Signed download links for the files participants upload.

Why this exists: the admin and the backup sheet need a link that actually downloads an entry. The
Drive link does that once a file reaches Drive, but a file that has not got there yet - because
Drive is misconfigured, or simply because the upload only just happened - would otherwise show as
an empty cell and a name with nothing behind it.

The link carries an HMAC of the submission id, so it cannot be guessed and cannot be edited to
reach another participant's file. It needs no login, which is what lets it be clicked straight out
of a spreadsheet cell, and it is therefore exactly as sensitive as a Drive "anyone with the link"
URL: treat the sheet as confidential.
"""
import hashlib
import hmac

from django.conf import settings
from django.urls import reverse

SALT = 'submission-download'


def token_for(submission_id: int) -> str:
    message = f'{SALT}:{submission_id}'.encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()[:32]


def token_is_valid(submission_id: int, token: str) -> bool:
    # compare_digest rather than == so a wrong token cannot be narrowed down by timing.
    return hmac.compare_digest(token_for(submission_id), (token or '').strip())


def path_for(submission) -> str:
    return f"{reverse('submission-download', args=[submission.pk])}?t={token_for(submission.pk)}"


def absolute_url_for(submission) -> str:
    """A full https://... link, for places that are read outside the site - email, the sheet."""
    base = getattr(settings, 'BACKEND_BASE_URL', '').rstrip('/')
    return f'{base}{path_for(submission)}' if base else path_for(submission)
