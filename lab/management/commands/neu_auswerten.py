from django.core.management.base import BaseCommand

from lab.engine import report
from lab.models import Run


class Command(BaseCommand):
    help = "Rechnet die Zahlen aller beendeten Läufe neu aus. Protokoll und Zusammenfassung bleiben, wie sie sind."

    def handle(self, *args, **options):
        count = 0
        for run in Run.objects.exclude(status__in=[Run.Status.QUEUED, Run.Status.RUNNING]).exclude(metrics={}):
            run.metrics = report.metrics(run)
            run.save(update_fields=["metrics"])
            count += 1
        self.stdout.write(f"{count} Läufe neu ausgewertet.")
