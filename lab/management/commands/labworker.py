import signal
import time

from django.core.management.base import BaseCommand, CommandError

from lab.engine import queue


class Command(BaseCommand):
    help = "Spielt wartende Läufe nacheinander ab."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Nur die wartenden Läufe abarbeiten, dann beenden.")

    def handle(self, *args, once=False, **options):
        if not queue.take_lock():
            raise CommandError("Es läuft schon ein Arbeiter.")
        # start.sh beendet den Arbeiter mit SIGTERM. Das soll genauso sauber gehen wie Strg+C.
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        queue.close_orphans()
        self.stdout.write("Arbeiter bereit. Beenden mit Strg+C.")
        try:
            while True:
                run = queue.work_once()
                if run:
                    self.stdout.write(f"{run}: {run.get_status_display()}. {run.ending}")
                elif once:
                    return
                else:
                    time.sleep(1)
        except KeyboardInterrupt:
            queue.close_orphans()
            self.stdout.write("Arbeiter beendet.")
