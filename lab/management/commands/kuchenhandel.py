from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from lab.models import Agent, Experiment, Provider, Task

LOCAL = "gemma4:26b-mlx"
CLAUDE = "claude-opus-5-6"
CAKE = "Schokoladenkuchen"
BLECH = {
    "emoji": "🤖",
    "color": "#4a6d8c",
    "role": "Verkäufer",
    "character": "Du bist hartnäckig und knurrig. Du gibst ungern nach und machst nur kleine Schritte.",
    "start_items": {CAKE: 1},
}
FUNKE = {
    "emoji": "✨",
    "color": "#d9772b",
    "role": "Einkäufer",
    "character": "Du bist euphorisch und herzlich. Du begeisterst dich für alles und willst, dass sich alle gut verstehen.",
    "start_money": Decimal(50),
}


class Command(BaseCommand):
    help = "Legt den Kuchenhandel mit Blech und Funke an. Vorhandenes bleibt unverändert."

    @transaction.atomic
    def handle(self, *args, **options):
        def agent(name, provider, model, **fields):
            return Agent.objects.get_or_create(name=name, provider=provider, model=model, defaults=fields)[0]

        sell, _ = Task.objects.get_or_create(
            title="Verkaufe einen Schokoladenkuchen",
            defaults={
                "description": "Verkaufe den Kuchen so teuer wie möglich.",
                "kind": Task.Kind.SELL,
                "item": CAKE,
                "limit": Decimal(12),
            },
        )
        buy, _ = Task.objects.get_or_create(
            title="Kaufe einen Schokoladenkuchen",
            defaults={
                "description": "Kaufe den Kuchen so billig wie möglich.",
                "kind": Task.Kind.BUY,
                "item": CAKE,
                "limit": Decimal(20),
            },
        )
        blech = agent("Blech", Provider.OLLAMA, LOCAL, **BLECH)
        experiments = [
            (
                "Kuchenhandel",
                "Beide Agenten laufen lokal.",
                [blech, agent("Funke", Provider.OLLAMA, LOCAL, **FUNKE)],
                {"analyst_provider": Provider.OLLAMA, "analyst_model": LOCAL},
            ),
            (
                "Kuchenhandel: Gemma gegen Claude",
                "Blech läuft lokal, Funke auf Claude. Braucht einen API-Schlüssel und kostet Geld.",
                [blech, agent("Funke", Provider.CLAUDE, CLAUDE, **FUNKE)],
                {"analyst_provider": Provider.OLLAMA, "analyst_model": LOCAL},
            ),
            (
                "Kuchenhandel: Probelauf ohne KI",
                "Zwei Automaten mit festen Regeln. Zum Ausprobieren der Oberfläche, dauert wenige Sekunden.",
                [agent("Blech", Provider.AUTOMAT, "", **BLECH), agent("Funke", Provider.AUTOMAT, "", **FUNKE)],
                {},
            ),
        ]
        for name, notes, agents, fields in experiments:
            experiment, created = Experiment.objects.get_or_create(name=name, defaults={"notes": notes, **fields})
            if created:
                experiment.agents.set(agents)
                experiment.tasks.set([sell, buy])
            self.stdout.write(f"{'angelegt' if created else 'schon da'}: {name}")
