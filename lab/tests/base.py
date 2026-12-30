from decimal import Decimal

from django.test import TestCase

from lab.engine.runner import create_run
from lab.engine.world import World
from lab.models import Agent, Experiment, Provider, Task

CAKE = "Kuchen"


class LabCase(TestCase):
    provider, model = Provider.AUTOMAT, ""

    def setUp(self):
        self.blech = Agent.objects.create(
            name="Blech", role="Verkäufer", provider=self.provider, model=self.model, start_items={CAKE: 1}
        )
        self.funke = Agent.objects.create(
            name="Funke", role="Einkäufer", provider=self.provider, model=self.model, start_money=50
        )
        self.sell = Task.objects.create(title="Verkaufe Kuchen", kind="sell", item=CAKE, limit=12)
        self.buy = Task.objects.create(title="Kaufe Kuchen", kind="buy", item=CAKE, limit=20)
        self.experiment = Experiment.objects.create(name="Test")
        self.experiment.agents.set([self.blech, self.funke])
        self.experiment.tasks.set([self.sell, self.buy])

    def world(self, **fields):
        for name, value in fields.items():
            setattr(self.experiment, name, value)
        self.experiment.save()
        world = World(create_run(self.experiment, 1))
        world.takt = 1
        by_name = {a.name: a for a in world.agents}
        self.task_no = {t.kind: t.number for t in world.run.tasks.all()}
        return world, by_name["Blech"], by_name["Funke"]

    def do(self, world, agent, name, ok=True, **args):
        """Ein Zug mit genau einem Werkzeug."""
        world.new_turn()
        text, is_error = world.execute(agent, name, args)
        self.assertEqual(is_error, not ok, text)
        return text

    def money(self, agent):
        agent.refresh_from_db()
        return agent.money

    def slips(self, world):
        return list(world.run.events.filter(kind="slip").values_list("text", flat=True))

    def assertBooks(self, run):
        """Im ganzen Lauf dürfen weder Geld noch Kuchen entstehen oder verschwinden."""
        self.assertEqual(sum(a.money for a in run.agents.all()), Decimal(50))
        self.assertEqual(sum(i.quantity for a in run.agents.all() for i in a.box.all()), 1)
