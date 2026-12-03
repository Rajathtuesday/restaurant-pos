"""
Each table name once in an outlet, ignoring case (2 Dec 2026).

First every name is cleaned (no spaces at the ends, one between words), and
a second table with a name already in use in its outlet is renamed
"t10 (2)", "t10 (3)": the first one made keeps its name. Then the database
holds the rule (orders/services/table_names.py says it in words).

Additive: the previous version still runs (core/tests/test_migrations_additive.py).
It can still try to save a duplicate; the database refuses it, and its views
answer that refusal with their plain "could not complete" message.
"""
import re

import django.db.models.functions.text
from django.db import migrations, models


def one_name_each(apps, schema_editor):
    Table = apps.get_model("orders", "Table")
    seen = {}                                   # outlet id -> lowercase names in use
    for table in Table.objects.filter(is_active=True).order_by("outlet_id", "id"):
        names = seen.setdefault(table.outlet_id, set())
        cleaned = re.sub(r"\s+", " ", table.name or "").strip() or "Table"
        name, n = cleaned, 1
        while name.lower() in names:
            n += 1
            name = f"{cleaned} ({n})"
        names.add(name.lower())
        if name != table.name:
            Table.objects.filter(pk=table.pk).update(name=name)


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0075_packed_dishes_carry_the_parcel_charge"),
    ]

    operations = [
        migrations.RunPython(one_name_each, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="table",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("name"), models.F("outlet"),
                condition=models.Q(is_active=True), name="table_name_once_per_outlet",
            ),
        ),
    ]
