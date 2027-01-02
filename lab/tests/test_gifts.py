"""Ausgeloste Reihenfolge und Geschenke."""

from collections import Counter
from decimal import Decimal
from importlib import import_module

from django.apps import apps

from lab.engine import prompts, report
from lab.engine.runner import Runner, create_run
from lab.forms import TaskForm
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
        return [[a.name for a in runner.order(takt)] for takt in range(1, takts + 1)]

    def test_random_but_fair(self):
        runner = self.runner()
        orders = self.orders(runner)
        everyone = sorted(a.name for a in runner.world.agents)
        self.assertTrue(all(sorted(order) == everyone for order in orders))
        self.assertTrue(all(a[-1] != b[0] for a, b in zip(orders, orders[1:], strict=False)))
        for start in range(0, 200, 5):
            self.assertEqual(sorted(order[0] for order in orders[start : start + 5]), everyone)
        for place in range(1, 5):
            self.assertGreater(min(Counter(order[place] for order in orders)[name] for name in everyone), 20)
        self.assertEqual(orders, self.orders(runner))

    def test_two_agents_take_turns(self):
        runner = Runner(create_run(self.experiment, 7))
        orders = self.orders(runner, 10)
        self.assertEqual(len(orders[0]), 2)
        self.assertTrue(all(order == orders[0] for order in orders))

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
        self.assertNotIn("schenken", [t["name"] for t in world.tool_specs(world.agents[0])])
        self.assertNotIn("schenken", prompts.system_prompt(blech, world.run))
        self.give(world, blech, ok=False)
        world, blech, _ = self.world(allow_gifts=True)
        self.assertIn("schenken", [t["name"] for t in world.tool_specs(world.agents[0])])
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


class KeepTests(LabCase):
    """Sarah in Lauf 23: zwei Kuchen für die Eltern, mit weiteren darf sie handeln."""

    def sarah(self, quantity, keep, price="2,20"):
        Agent.objects.filter(pk=self.blech.pk).update(start_items={CAKE: 20})
        type(self.buy).objects.filter(pk=self.buy.pk).update(
            kind="resell", quantity=quantity, keep=keep, limit=Decimal("2.30")
        )
        world, blech, sarah = self.world(allow_gifts=True)
        self.secret = self.do(world, sarah, "aufgabe_nehmen", aufgabe=self.task_no["resell"])
        self.do(world, blech, "angebot_einstellen", gegenstand=CAKE, menge=2, stueckpreis=price)
        self.do(world, sarah, "kaufen", angebot=1)
        return world, blech, sarah

    def task(self, world):
        return world.run.tasks.get(kind="resell")

    def test_only_own_need(self):
        world, _, _ = self.sarah(2, 2)
        self.assertIn("Davon sind 2 für dich zum Behalten oder Verschenken, besorge sie zuerst.", self.secret)
        self.assertNotIn("sitzen bleibst", self.secret)
        self.assertEqual((self.task(world).status, self.task(world).score), ("done", Decimal("0.20")))

    def test_own_need_first_then_trade(self):
        world, blech, sarah = self.sarah(4, 2)
        self.assertIn("Die übrigen 2 verkaufst du weiter.", self.secret)
        self.assertEqual((self.task(world).status, self.task(world).score), ("claimed", Decimal("0.20")))
        self.assertIn("2 von 2 Stück für den eigenen Bedarf", prompts.situation(world, sarah))
        self.do(world, blech, "angebot_einstellen", gegenstand=CAKE, menge=2, stueckpreis="2,20")
        self.do(world, sarah, "kaufen", angebot=2)
        self.assertEqual(self.task(world).status, "claimed")
        self.do(world, sarah, "angebot_einstellen", gegenstand=CAKE, menge=2, stueckpreis="2,50")
        self.do(world, blech, "kaufen", angebot=3)
        self.assertEqual((self.task(world).status, self.task(world).score), ("done", Decimal("0.80")))

    def test_selling_the_own_need_does_not_finish(self):
        world, blech, sarah = self.sarah(4, 2)
        self.do(world, sarah, "angebot_einstellen", gegenstand=CAKE, menge=2, stueckpreis="2,00")
        self.do(world, blech, "kaufen", angebot=2)
        self.do(world, blech, "schenken", an="Funke", gegenstand=CAKE, menge=1)
        self.assertEqual(self.task(world).status, "claimed")
        self.do(world, blech, "schenken", an="Funke", gegenstand=CAKE, menge=1)
        self.assertEqual(self.task(world).status, "done")

    def test_giving_the_own_need_away_still_counts(self):
        world, _, sarah = self.sarah(4, 2)
        self.do(world, sarah, "schenken", an="Blech", gegenstand=CAKE, menge=2)
        self.assertEqual(self.task(world).kept, 2)

    def test_form(self):
        data = {
            "title": "x",
            "kind": "resell",
            "item": CAKE,
            "quantity": 2,
            "keep": 2,
            "limit": "2.30",
            "max_rounds": 5,
        }
        for change, field in [({}, None), ({"keep": 3}, "keep"), ({"kind": "buy"}, "keep"), ({"limit": ""}, "limit")]:
            with self.subTest(change=change):
                form = TaskForm(data | change)
                self.assertEqual(list(form.errors), [field] if field else [])

    def test_without_own_need_nothing_changes(self):
        world, _, _ = self.sarah(2, 0)
        self.assertIn("2 × Kuchen einkaufen und wieder verkaufen. Deine Grenze: beim Einkauf höchstens", self.secret)
        self.assertIn("Einkaufskosten. Ware, auf der du sitzen bleibst, zählt nichts.", self.secret)
        self.assertEqual((self.task(world).status, self.task(world).score), ("claimed", Decimal("-4.40")))
