"""Verkäufer mit Restware kommen auch nach erledigter Aufgabe weiter dran."""

from lab.engine import prompts
from lab.engine.runner import Runner, create_run
from lab.models import Agent

from .base import CAKE, LabCase


class LeftoverTests(LabCase):
    def setUp(self):
        super().setUp()
        Agent.objects.filter(pk=self.blech.pk).update(start_items={CAKE: 5})
        self.runner = Runner(create_run(self.experiment, 1))
        self.world_ = self.runner.world
        self.by = {a.name: a for a in self.world_.agents}
        self.asked = []
        self.runner.converse = lambda agent: self.asked.append(agent.name)
        self.status("sell", "Blech", "done")
        self.status("buy", "Funke", "claimed")

    def status(self, kind, name, status):
        self.runner.run.tasks.filter(kind=kind).update(assignee=self.by[name], status=status)

    def turns(self, name, count=3):
        self.asked.clear()
        for _ in range(count):
            self.runner.turn(self.by[name])
        return len(self.asked)

    def test_asked_again_while_somebody_is_looking(self):
        self.assertEqual(self.turns("Blech"), 3)
        text = prompts.situation(self.world_, self.by["Blech"])
        self.assertIn("du hast noch 5 × Kuchen", text)
        self.assertIn("Deine Grenze bleibt: mindestens 12,00 €", text)
        self.assertNotIn("du hast noch", prompts.situation(self.world_, self.by["Funke"]))

    def test_not_without_a_buyer(self):
        self.status("buy", "Funke", "done")
        self.assertEqual(self.turns("Blech"), 1)

    def test_not_without_goods(self):
        self.by["Blech"].box.all().delete()
        self.assertEqual(self.turns("Blech"), 1)

    def test_offer_without_a_task(self):
        """Wer etwas anbietet, aber die Verkaufsaufgabe nie übernommen hat, soll den Preis senken können."""
        self.runner.run.tasks.filter(kind="sell").update(assignee=None, status="open")
        self.assertEqual(self.turns("Blech"), 1)
        offer = {"gegenstand": CAKE, "menge": 1, "stueckpreis": "30"}
        self.do(self.world_, self.by["Blech"], "angebot_einstellen", **offer)
        self.assertEqual(self.turns("Blech"), 3)
        self.status("buy", "Funke", "done")
        self.assertEqual(self.turns("Blech"), 0)

    def test_baker_without_goods(self):
        self.by["Blech"].box.all().delete()
        self.runner.run.agents.filter(name="Blech").update(can_bake=True)
        self.by["Blech"].refresh_from_db()
        self.assertEqual(self.turns("Blech"), 3)
        self.status("buy", "Funke", "done")
        self.assertEqual(self.turns("Blech"), 0)

    def test_buyers_with_goods_are_left_alone(self):
        oma = Agent.objects.create(name="Oma", role="Gast", provider="automat", start_items={CAKE: 3})
        self.experiment.agents.add(oma)
        runner = Runner(create_run(self.experiment, 2))
        agent = next(a for a in runner.world.agents if a.name == "Oma")
        runner.run.tasks.filter(kind="sell").update(status="claimed", assignee=runner.world.agents[0])
        self.assertEqual(runner.world.leftovers(agent), [])

    def test_standstill_still_ends_the_run(self):
        self.runner.run.max_takts = 30
        self.assertIn("Stillstand", self.runner.play())
