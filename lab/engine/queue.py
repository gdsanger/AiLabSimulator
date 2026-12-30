"""Der Arbeiter: holt wartende Läufe aus der Datenbank und spielt sie nacheinander.

Eine Sperre in Postgres sorgt dafür, dass immer nur einer arbeitet. Zwei große lokale
Modelle passen kaum gleichzeitig in den Speicher.
"""

from django.db import connection
from django.utils import timezone

from lab.models import Run

from .runner import Runner

LOCK = 740_2027


def take_lock():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [LOCK])
        return cursor.fetchone()[0]


def worker_alive():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND objid = %s AND granted "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()))",
            [LOCK],
        )
        return cursor.fetchone()[0]


def close_orphans():
    """Läufe, die ein abgebrochener Arbeiter offen gelassen hat."""
    return Run.objects.filter(status=Run.Status.RUNNING).update(
        status=Run.Status.FAILED, ending="Der Arbeiter wurde mitten im Lauf beendet.", finished_at=timezone.now()
    )


def work_once():
    run = Run.objects.filter(status=Run.Status.QUEUED).order_by("id").first()
    if not run:
        return None
    # Zwischen Lesen und Starten kann der Lauf in der Oberfläche gestoppt worden sein.
    if not Run.objects.filter(pk=run.pk, status=Run.Status.QUEUED).update(status=Run.Status.RUNNING):
        run.refresh_from_db()
        return run
    Runner(run).execute()
    return run
