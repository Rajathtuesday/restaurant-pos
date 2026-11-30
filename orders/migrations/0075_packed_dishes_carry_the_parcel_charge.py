# Packed dishes carry the parcel charge (30 Nov 2026): orders/services/parcel.py.

from django.db import migrations, models


def keep_every_parcel_charge_as_billed(apps, schema_editor):
    """Every order that already has a parcel charge keeps that exact amount:
    the Parcel button set it as one amount, for the whole order. Pressing the
    button again on an open one works it out from the dishes from then on."""
    Order = apps.get_model("orders", "Order")
    Order.objects.filter(parcel_surcharge__gt=0).update(parcel_fixed=True, packed=True)


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0074_orderitem_not_accepted'),
    ]

    operations = [
        migrations.AddField(
            model_name='order',
            name='packed',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name='order',
            name='parcel_fixed',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name='order',
            name='parcel_flat',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='parcel_each',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
        ),
        migrations.RunPython(keep_every_parcel_charge_as_billed, migrations.RunPython.noop),
    ]
