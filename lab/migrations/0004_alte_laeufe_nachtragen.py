"""Trägt bei alten Läufen nach, zu welcher Aufgabe ein Geschäft gehörte, und benennt Teilverkäufe richtig."""

from django.db import migrations


def fill_in(apps, schema_editor):
    task_model = apps.get_model("lab", "RunTask")
    listing_model = apps.get_model("lab", "Listing")
    sides = {"sell": ("seller_id", "sell_task"), "buy": ("buyer_id", "buy_task")}
    for task in task_model.objects.filter(kind__in=sides, traded__gt=0, assignee__isnull=False):
        party, field = sides[task.kind]
        deals = listing_model.objects.filter(
            run_id=task.run_id, status="sold", item__iexact=task.item.strip(), **{party: task.assignee_id, field: None}
        )
        # Nur zuordnen, wenn es genau aufgeht. Sonst bleibt es bei der bekannten Menge.
        if sum(d.quantity for d in deals) == task.traded:
            deals.update(**{field: task.id})
        if task.status == "failed":
            task.status = "partial"
            task.save(update_fields=["status"])


class Migration(migrations.Migration):
    dependencies = [("lab", "0003_makler_und_abrechnung")]
    operations = [migrations.RunPython(fill_in, migrations.RunPython.noop)]
