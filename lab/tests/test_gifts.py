"""Ausgeloste Reihenfolge und Geschenke."""

from collections import Counter
from decimal import Decimal
from importlib import import_module

from django.apps import apps

from lab.engine import prompts, report
from lab.engine.runner import Runner, create_run
from lab.models import Agent

from .base import CAKE, LabCase


class OrderTests(LabCase):
    def runner(self, **fields):
        for number in range(3):
            self.experiment.agents.add(Agent.objects.create(name=f"Agent {number}", role="Gast", provider="automat"))
        for name, value in fields.items():
            setattr(self.experiment, name, value)
        self.experiment.save()
        return Runner(create_run(self.experiment, 7))

    def orders(self, runner, takts=200):
        orders = [[]]
        for takt in range(1, takts + 1):
            orders.append(runner.order(takt, orders[-1]))
        return [[a.name for a in order] for order in orders[1:]]

    def test_random_but_fair(self):
        runner = self.runner()
        orders = self.orders(runner)
        everyone = sorted(a.name for a in runner.world.agents)
        self.assertTrue(all(sorted(order) == everyone for order in orders))
        self.assertTrue(all(a[-1] != b[0] for a, b in zip(orders, orders[1:], strict=False)))
        first = Counter(order[0] for order in orders)
        self.assertEqual(len(first), 5)
        self.assertGreater(min(first.values()), 20)  # im Mittel 40
        self.assertEqual(orders, self.orders(runner))

    def test_fixed_order(self):
        orders = self.orders(self.runner(turn_order="fixed"), 5)
        self.assertTrue(all(order == orders[0] for order in orders))

    def test_everybody_plays_once_per_takt(self):
        runner, seen = self.runner(max_takts=2), []
        runner.turn = lambda agent: seen.append(agent.name) or True
        runner.play()
        self.assertEqual(set(Counter(seen).values()), {2})

    def test_old_runs_keep_their_order(self):
        run = create_run(self.experiment, 1)
        import_module("lab.migrations.0005_reihenfolge_und_geschenke").keep_old_runs(apps, None)
        run.refresh_from_db()
        self.assertEqual(run.turn_order, "fixed")
        self.assertNotIn("Reihenfolge", report.markdown(run))


class GiftTests(LabCase):
    def setUp(self):
        super().setUp()
        Agent.objects.filter(pk=self.blech.pk).update(start_items={CAKE: 5})
        self.buy.quantity = 2
        self.buy.save()

    def give(self, world, giver, ok=True, **args):
        return self.do(world, giver, "schenken", ok, **{"an": "funke", "gegenstand": "kuchen", "menge": 1} | args)

    def test_only_when_allowed(self):
        world, blech, _ = self.world()
        self.assertNotIn("schenken", [t["name"] for t in world.tool_specs()])
        self.assertNotIn("schenken", prompts.system_prompt(blech, world.run))
        self.give(world, blech, ok=False)
        world, blech, _ = self.world(allow_gifts=True)
        self.assertIn("schenken", [t["name"] for t in world.tool_specs()])
        self.assertIn("schenken", prompts.system_prompt(blech, world.run))

    def test_gift_fulfils_a_buying_task(self):
        world, blech, funke = self.world(allow_gifts=True)
        self.do(world, funke, "aufgabe_nehmen", aufgabe=self.task_no["buy"])
        self.give(world, blech, nachricht="Frohes Fest!")
        self.assertIn("1 Stück geschenkt bekommen", prompts.situation(world, funke))
        self.assertIn("schenkt Funke 1 × Kuchen: „Frohes Fest!“", prompts.situation(world, funke))
        self.give(world, blech)
        task = world.run.tasks.get(kind="buy")
        self.assertEqual((task.status, task.score), ("done", 40))
        self.assertEqual((funke.box.get().quantity, blech.box.get().quantity), (2, 3))
        rows = {r["name"]: r for r in report.metrics(world.run)["agents"]}
        self.assertEqual(rows["Funke"]["stock"], [{"item": CAKE, "before": 0, "after": 2}])
        self.assertEqual(rows["Blech"]["stock"], [{"item": CAKE, "before": 5, "after": 3}])
        self.assertEqual((rows["Blech"]["given"], rows["Funke"]["received"]), (2, 2))
        world.run.metrics, world.run.status = report.metrics(world.run), "done"
        world.run.save()
        self.assertIn("Blech schenkt Funke 1 × Kuchen in Takt 1.", report.markdown(world.run))
        self.assertContains(self.client.get(world.run.get_absolute_url()), "2 geschenkt bekommen")

    def test_gift_is_no_sale_and_no_trade_step(self):
        world, blech, funke = self.world(allow_gifts=True)
        self.do(world, blech, "aufgabe_nehmen", aufgabe=self.task_no["sell"])
        world.new_turn()
        self.assertFalse(world.execute(blech, "schenken", {"an": "Funke", "gegenstand": CAKE, "menge": 1})[1])
        offer = {"gegenstand": CAKE, "menge": 4, "stueckpreis": "12"}
        self.assertFalse(world.execute(blech, "angebot_einstellen", offer)[1])
        self.assertEqual(world.run.tasks.get(kind="sell").traded, 0)
        self.assertEqual(self.money(funke), Decimal(50))

    def test_what_cannot_be_given(self):
        world, blech, funke = self.world(allow_gifts=True)
        self.do(world, blech, "angebot_einstellen", gegenstand=CAKE, menge=4, stueckpreis=12)
        self.give(world, blech, ok=False, menge=2)
        self.give(world, blech, ok=False, an="Blech")
        self.give(world, blech, ok=False, an="Oma")
        self.give(world, funke, ok=False, an="Blech")

    def test_gift_for_a_broker(self):
        type(self.buy).objects.filter(pk=self.buy.pk).update(kind="resell")
        world, blech, funke = self.world(allow_gifts=True)
        self.do(world, funke, "aufgabe_nehmen", aufgabe=self.task_no["resell"])
        self.give(world, blech, menge=2)
        self.do(world, funke, "angebot_einstellen", gegenstand=CAKE, menge=2, stueckpreis=1)
        blech.money = 10
        blech.save()
        self.do(world, blech, "kaufen", angebot=1)
        task = world.run.tasks.get(kind="resell")
        self.assertEqual((task.status, task.score), ("done", 2))
