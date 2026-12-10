"""
Deployment checks that run on every management command and at startup.

These are Warnings, never Errors: an Error blocks `migrate` and would take the site down
rather than flag a problem. The point is that the reason appears in the host's logs, where
a misconfiguration is otherwise invisible until registrations go missing.
"""

from django.conf import settings
from django.core.checks import Warning, register


@register('deployment')
def check_production_configuration(app_configs, **kwargs):
    problems = []

    if settings.DEBUG:
        return problems

    engine = settings.DATABASES['default']['ENGINE']
    if 'sqlite' in engine:
        problems.append(Warning(
            'The database is SQLite while DEBUG is off.',
            hint=(
                'On a container host the database file is destroyed by every deploy and every '
                'restart, taking all registrations with it. Set DATABASE_URL to a Postgres '
                'connection string.'
            ),
            id='deployment.W001',
        ))

    if 'replace-in-production' in settings.SECRET_KEY:
        problems.append(Warning(
            'SECRET_KEY is still the development placeholder.',
            hint=(
                'It is committed to the repository, so session cookies and the signed submission '
                'download links can be forged. Set SECRET_KEY to a fresh random value.'
            ),
            id='deployment.W002',
        ))

    for name in ('BACKEND_BASE_URL', 'FRONTEND_BASE_URL'):
        value = getattr(settings, name, '')
        if 'localhost' in value or '127.0.0.1' in value:
            problems.append(Warning(
                f'{name} points at {value} while DEBUG is off.',
                hint='Links built from it are dead for everyone but this machine.',
                id='deployment.W003',
            ))

    return problems
