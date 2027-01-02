"""Ein Agent mit Backwerkzeug: eigene Sorten, fertig nach einer Runde."""

from django.urls import reverse

from lab.engine import prompts, report
from lab.engine.providers import Call, Reply
from lab.engine.runner import Runner, create_run
from lab.models import Agent, InventoryItem

from .base import CAKE, LabCase

NEW = "Vegane Rote-Bete-Torte"


class BakingTests(LabCase):
    def setUp(self):
        super().setUp()
        Agent.objects.filter(pk=self.blech.pk).update(can_bake=True)

    def box(self, agent):
        return {i.name: i.quantity for i in agent.box.all()}

    def test_ready_after_the_takt(self):
        world, blech, funke = self.world()
        self.do(world, blech, "backen", gegenstand=NEW, menge=3)
        self.assertEqual(self.box(blech), {CAKE: 1})
        offer = {"gegenstand": NEW, "menge": 3, "stueckpreis": "2,50", "an": "Funke"}
        self.assertIn("noch im Ofen", self.do(world, blech, "angebot_einstellen", ok=False, **offer))
        world.finish_baking()
        world.finish_baking()
        self.assertEqual(self.box(blech), {CAKE: 1, NEW: 3})
        self.do(world, blech, "angebot_einstellen", **offer)
        self.do(world, funke, "kaufen", angebot=1)
        self.assertEqual(self.box(funke), {NEW: 3})

    def test_known_sorts_are_restocked(self):
        world, blech, _ = self.world()
        for name in ("kuchen", " KUCHEN ", "rote  grütze", "Rote Grütze"):
            self.do(world, blech, "backen", gegenstand=name, menge=2)
        world.finish_baking()
        self.assertEqual(self.box(blech), {CAKE: 5, "rote grütze": 4})

    def test_baking_is_no_trade_step(self):
        world, blech, _ = self.world()
        world.new_turn()
        calls = [
            ("backen", {"gegenstand": NEW, "menge": 1}),
            ("angebot_einstellen", {"gegenstand": CAKE, "menge": 1, "stueckpreis": "5"}),
            ("backen", {"gegenstand": "Mohnschnecke", "menge": 1}),
        ]
        for name, args in calls:
            self.assertFalse(world.execute(blech, name, args)[1])

    def test_not_everything_goes(self):
        world, blech, funke = self.world()
        self.do(world, funke, "backen", ok=False, gegenstand=NEW, menge=1)
        self.do(world, blech, "backen", ok=False, gegenstand="Geld", menge=1)
        self.do(world, blech, "backen", ok=False, gegenstand="x" * 61, menge=1)
        self.do(world, blech, "backen", ok=False, gegenstand=CAKE, menge=100_000_000)
        self.assertFalse(world.run.bakings.exists())

    def test_who_knows_about_it(self):
        world, blech, funke = self.world()
        names = [{t["name"] for t in world.tool_specs(a)} for a in (blech, funke)]
        self.assertIn("backen", names[0])
        self.assertNotIn("backen", names[1])
        self.assertIn("Du kannst backen", prompts.system_prompt(blech, world.run))
        self.assertIn("Backen kann hier: Blech", prompts.system_prompt(funke, world.run))
        world.run.agents.update(can_bake=False)
        self.assertNotIn("backen", prompts.system_prompt(funke, world.run).lower())

    def test_a_whole_run_with_report(self):
        self.experiment.max_takts = 2
        runner = Runner(create_run(self.experiment, 1))

        class Baker:
            def chat(self, system, messages, tools, budget=None):
                if messages[-1]["role"] == "tool":
                    return Reply(calls=[Call("1", "warten", {})])
                return Reply(calls=[Call("1", "backen", {"gegenstand": NEW, "menge": 2})])

        blech = next(a for a in runner.world.agents if a.name == "Blech")
        runner.providers[blech.id] = Baker()
        runner.execute()
        run = runner.run
        self.assertEqual(InventoryItem.objects.get(owner=blech, name=NEW).quantity, 4)
        row = next(r for r in run.metrics["agents"] if r["name"] == "Blech")
        self.assertEqual(row["baked"], 4)
        self.assertIn({"item": NEW, "before": 0, "after": 4}, row["stock"])
        text = report.markdown(run)
        self.assertIn(f"Blech backt 2 × {NEW} in Takt 1.", text)
        self.assertIn("4 Stück gebacken", text)
        self.assertContains(self.client.get(run.get_absolute_url()), "4 gebacken")

    def test_oven_is_visible_while_baking(self):
        world, blech, _ = self.world()
        self.do(world, blech, "backen", gegenstand=NEW, menge=3)
        self.assertContains(self.client.get(world.run.get_absolute_url()), f"Im Ofen: 3 × {NEW}")
        self.assertContains(self.client.get(reverse("agent_edit", args=[self.blech.pk])), "Kann backen")
