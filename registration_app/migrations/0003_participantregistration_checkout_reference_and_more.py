import uuid
from django.db import migrations, models


def populate_checkout_references(apps, schema_editor):
    ParticipantRegistration = apps.get_model('registration_app', 'ParticipantRegistration')
    for reg in ParticipantRegistration.objects.all():
        if not reg.checkout_reference:
            reg.checkout_reference = f'CHK-{uuid.uuid4().hex[:10].upper()}'
            reg.save(update_fields=['checkout_reference'])


class Migration(migrations.Migration):

    dependencies = [
        ('registration_app', '0002_paymenttransaction_payment_reference_id'),
    ]

    operations = [
        migrations.AddField(
            model_name='participantregistration',
            name='checkout_reference',
            field=models.CharField(
                db_index=True,
                editable=False,
                max_length=24,
                null=True,
            ),
        ),
        migrations.RunPython(populate_checkout_references, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='participantregistration',
            name='checkout_reference',
            field=models.CharField(
                db_index=True,
                editable=False,
                max_length=24,
                unique=True,
            ),
        ),
        migrations.AlterField(
            model_name='participantregistration',
            name='registration_id',
            field=models.CharField(
                blank=True,
                db_index=True,
                editable=False,
                max_length=24,
                null=True,
                unique=True,
            ),
        ),
    ]
