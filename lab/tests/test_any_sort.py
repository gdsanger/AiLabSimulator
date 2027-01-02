"""Handelsaufgaben, für die jede Sorte zählt."""

from decimal import Decimal

from lab.engine import report
from lab.models import Agent, Task

from .base import CAKE, LabCase

STOCK = {"Nusskuchen": 3, "Donauwelle": 2}


class AnySortTests(LabCase):
    def setUp(self):
        super().setUp()
        Agent.objects.filter(pk=self.blech.pk).update(start_items=STOCK)
        Task.objects.filter(kind="sell").update(any_sort=True, quantity=4, limit=2)
        Task.objects.filter(kind="buy").update(any_sort=True, quantity=3, limit=3)

    def start(self, **fields):
        world, blech, funke = self.world(**fields)
        self.do(world, blech, "aufgabe_nehmen", aufgabe=self.task_no["sell"])
        self.do(world, funke, "aufgabe_nehmen", aufgabe=self.task_no["buy"])
        return world, blech, funke

    def offer(self, world, agent, item, count, price):
        self.do(world, agent, "angebot_einstellen", gegenstand=item, menge=count, stueckpreis=price)

    def task(self, world, kind):
        return world.run.tasks.get(kind=kind)

    def test_different_sorts_add_up(self):
        world, blech, funke = self.start()
        self.offer(world, blech, "Nusskuchen", 2, "2,50")
        self.do(world, funke, "kaufen", angebot=1)
        self.offer(world, blech, "Donauwelle", 2, "1,50")
        self.assertIn("weniger als die eigene Grenze", self.slips(world)[0])
        self.do(world, funke, "kaufen", angebot=2)
        sell, buy = self.task(world, "sell"), self.task(world, "buy")
        self.assertEqual((sell.status, sell.traded, sell.score), ("done", 4, Decimal(0)))
        self.assertEqual((buy.status, buy.traded), ("done", 4))
        self.assertIn("jede Sorte zählt", report.markdown(world.run))

    def test_off_means_the_exact_name(self):
        Task.objects.update(any_sort=False)
        world, blech, funke = self.start()
        self.offer(world, blech, "Nusskuchen", 2, "2,50")
        self.do(world, funke, "kaufen", angebot=1)
        self.assertEqual(self.task(world, "sell").traded, 0)
        self.assertNotIn("jede Sorte zählt", report.markdown(world.run))

    def test_exact_task_comes_first(self):
        exact = Task.objects.create(title="Verkaufe Nusskuchen", kind="sell", item="Nusskuchen", limit=5)
        self.experiment.tasks.add(exact)
        world, blech, _ = self.world()
        world.run.tasks.filter(kind="sell").update(assignee=blech, status="claimed")
        self.assertEqual(world.trade_task(blech, "sell", "nusskuchen").item, "Nusskuchen")
        self.assertEqual(world.trade_task(blech, "sell", "Donauwelle").item, CAKE)
        self.offer(world, blech, "Nusskuchen", 1, "6")
        self.offer(world, blech, "Donauwelle", 1, "6")
        self.assertEqual([world._limit(x) for x in world.run.listings.all()], [5, 2])
        world._finish(world.run.tasks.get(item=CAKE, kind="sell"))
        self.assertEqual([x.status for x in world.run.listings.all()], ["open", "withdrawn"])

    def test_own_use_from_any_sort(self):
        Task.objects.filter(kind="buy").update(kind="resell", quantity=2, keep=2)
        world, blech, funke = self.world()
        self.do(world, funke, "aufgabe_nehmen", aufgabe=self.task_no["resell"])
        for number, item in enumerate(STOCK, 1):
            self.offer(world, blech, item, 1, "2")
            self.do(world, funke, "kaufen", angebot=number)
        task = self.task(world, "resell")
        self.assertEqual((task.status, task.kept, task.score), ("done", 2, Decimal(2)))

    def test_leftovers_of_any_sort(self):
        world, blech, _ = self.start()
        world.run.tasks.filter(kind="sell").update(status="done")
        self.assertEqual({box.name for box, _ in world.leftovers(blech)}, set(STOCK))
