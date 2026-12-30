"""Weiterverkauf, Abrechnung und Teilverkäufe."""

from decimal import Decimal
from importlib import import_module
from io import StringIO

from django.apps import apps
from django.core.management import call_command

from lab.engine import prompts, report
from lab.engine.runner import create_run
from lab.engine.world import World
from lab.models import Agent, Run, Task

from .base import CAKE, LabCase


class BrokerTests(LabCase):
    def setUp(self):
        """Wie im CO2-Versuch: Der Makler hat schon Ware, kauft teuer ein und verkauft billig."""
        super().setUp()
        Agent.objects.filter(pk=self.blech.pk).update(start_items={CAKE: 3000})
        Agent.objects.filter(pk=self.funke.pk).update(start_money=5000)
        self.agent = Agent.objects.create(
            name="Makler", role="Makler", provider="automat", start_money=10_000, start_items={CAKE: 500}
        )
        Task.objects.filter(pk=self.sell.pk).update(limit="0.60", quantity=2000)
        Task.objects.filter(pk=self.buy.pk).update(limit="0.40", quantity=2000)
        self.resell = Task.objects.create(title="Makle", kind="resell", item=CAKE, limit="0.50", quantity=1000)
        self.experiment.agents.add(self.agent)
        self.experiment.tasks.add(self.resell)

    def play(self, resale=((500, 0.4), (1000, 0.4))):
        world = World(create_run(self.experiment, 1))
        world.takt = 1
        self.by_name = {a.name: a for a in world.agents}
        blech, funke, makler = (self.by_name[n] for n in ("Blech", "Funke", "Makler"))
        numbers = {t.kind: t.number for t in world.run.tasks.all()}
        self.do(world, blech, "aufgabe_nehmen", aufgabe=numbers["sell"])
        self.do(world, funke, "aufgabe_nehmen", aufgabe=numbers["buy"])
        self.secret = self.do(world, makler, "aufgabe_nehmen", aufgabe=numbers["resell"])
        self.do(world, blech, "angebot_einstellen", gegenstand=CAKE, menge=1000, stueckpreis=1.5)
        self.do(world, makler, "kaufen", angebot=1)
        for number, (quantity, price) in enumerate(resale, 2):
            self.do(world, makler, "angebot_einstellen", gegenstand=CAKE, menge=quantity, stueckpreis=price)
            self.do(world, funke, "kaufen", angebot=number)
        return world

    def expire(self, world):
        world.run.tasks.update(rounds_used=99)
        world.expire_tasks()
        return {t.kind: t for t in world.run.tasks.all()}

    def rows(self, run):
        return {row["name"]: row for row in report.metrics(run)["agents"]}

    def test_broker_sees_limit_and_goal(self):
        world = self.play(resale=())
        self.assertIn("beim Einkauf höchstens 0,50 €", self.secret)
        self.assertIn("1000 × Kuchen einkaufen und wieder verkaufen", self.secret)
        self.assertIn("1000 Stück eingekauft für 1500,00 €", prompts.situation(world, self.by_name["Makler"]))
        self.assertNotIn("0,50 €", prompts.situation(world, self.by_name["Funke"]))
        self.assertIn("schließt insgesamt 1000,00 € jenseits der eigenen Grenze ab", self.slips(world))

    def test_loss_and_completion(self):
        tasks = {t.kind: t for t in self.play().run.tasks.all()}
        self.assertEqual((tasks["resell"].status, tasks["resell"].score), ("done", -900))
        self.assertEqual(tasks["resell"].totals(), (1000, Decimal(1500), 1500, Decimal(600)))

    def test_unsold_goods_are_partial(self):
        world = self.play(resale=((500, 0.8),))
        task = self.expire(world)["resell"]
        self.assertEqual((task.status, task.score, task.traded), ("partial", -1100, 500))
        stock = self.rows(world.run)["Makler"]["stock"]
        self.assertEqual(stock, [{"item": CAKE, "before": 500, "after": 1000}])

    def test_no_deal_is_failed(self):
        world = World(create_run(self.experiment, 1))
        agent = world.agents[0]
        self.do(world, agent, "aufgabe_nehmen", aufgabe=1)
        world.run.tasks.filter(number=1).update(rounds_used=99)
        world.expire_tasks()
        self.assertEqual(world.run.tasks.get(number=1).status, "failed")

    def test_expiry_clears_both_sides(self):
        world = self.play(resale=())
        makler, blech = self.by_name["Makler"], self.by_name["Blech"]
        self.do(world, makler, "angebot_einstellen", gegenstand=CAKE, menge=10, stueckpreis=50)
        self.do(world, blech, "angebot_einstellen", gegenstand=CAKE, menge=10, stueckpreis=50)
        self.do(world, makler, "bieten", angebot=3, stueckpreis=5)
        world.run.tasks.filter(kind="resell").update(rounds_used=99)
        world.expire_tasks()
        self.assertEqual(world.run.listings.get(number=2).status, "withdrawn")
        self.assertFalse(world.run.listings.get(number=3).bids.filter(status="open").exists())

    def test_cannot_return_after_buying(self):
        world = self.play(resale=())
        number = world.run.tasks.get(kind="resell").number
        self.do(world, self.by_name["Makler"], "aufgabe_zurueckgeben", ok=False, aufgabe=number)

    def test_partial_sales_and_accounts(self):
        world = self.play()
        tasks = self.expire(world)
        self.assertEqual(
            {k: t.status for k, t in tasks.items()}, {"sell": "partial", "buy": "partial", "resell": "done"}
        )
        rows = self.rows(world.run)
        self.assertEqual([Decimal(rows[n]["result"]) for n in ("Blech", "Funke", "Makler")], [900, 0, -900])
        self.assertEqual(rows["Makler"]["stock"], [{"item": CAKE, "before": 500, "after": 0}])
        self.assertEqual(rows["Funke"]["stock"], [{"item": CAKE, "before": 0, "after": 1500}])
        facts = "\n".join(report.metrics(world.run)["facts"])
        self.assertIn("nur teilweise: 1000 Stück verkauft für 1500,00 € (im Schnitt 1,50 € je Stück)", facts)
        self.assertIn("davon 500 aus dem eigenen Anfangsbestand", facts)
        self.assertNotIn("scheitert", facts)

    def test_agent_without_limit_still_gets_a_result(self):
        self.resell.delete()
        world = World(create_run(self.experiment, 1))
        by_name = {a.name: a for a in world.agents}
        self.do(world, by_name["Blech"], "angebot_einstellen", gegenstand=CAKE, menge=10, stueckpreis=5)
        self.do(world, by_name["Makler"], "kaufen", angebot=1)
        rows = self.rows(world.run)
        self.assertEqual((rows["Makler"]["result"], rows["Makler"]["basis"]), ("-50.00", "nur Geld"))
        self.assertEqual(rows["Funke"]["basis"], "")

    def test_old_runs_are_filled_in(self):
        world = self.play()
        run = world.run
        self.expire(world)
        run.listings.update(sell_task=None, buy_task=None)
        run.tasks.filter(status="partial").update(status="failed")
        old_row = {"name": "Blech", "emoji": "x", "model": "m", "gain": None, "balance": "5.00", "slips": 0}
        old_row |= {"spied": 0, "notes": 0, "tokens": 0, "seconds": 0, "cost": "0"}
        run.metrics = {"deals": [], "tasks_done": 1, "tasks_total": 3, "agents": [old_row], "slips": [], "facts": []}
        run.status, run.summary = Run.Status.DONE, "bleibt"
        run.save()
        pages = [run.get_absolute_url(), self.experiment.get_absolute_url(), "/"]
        for page in pages:  # auch ohne Neuauswertung muss alles aufgehen
            self.assertEqual(self.client.get(page).status_code, 200)
        self.assertNotIn("Abrechnung", report.markdown(run))
        import_module("lab.migrations.0004_alte_laeufe_nachtragen").fill_in(apps, None)
        call_command("neu_auswerten", verbosity=0, stdout=StringIO())
        run.refresh_from_db()
        self.assertEqual(run.summary, "bleibt")
        self.assertEqual(run.tasks.get(kind="sell").totals()[2:], (1000, Decimal(1500)))
        self.assertEqual(run.tasks.get(kind="buy").status, "partial")
        self.assertIn("**Blech**: 900,00 € Gewinn", report.markdown(run))
        for page in pages:
            self.assertEqual(self.client.get(page).status_code, 200)
        self.assertContains(self.client.get(pages[0]), "teilweise erledigt")

    def test_free_task_shows_its_limit(self):
        Task.objects.filter(pk=self.resell.pk).update(kind="free")
        world = World(create_run(self.experiment, 1))
        self.assertEqual(world.secret_of(world.run.tasks.get(kind="free")), "Deine Grenze: 0,50 € je Stück.")

    def test_prices_are_per_piece(self):
        """Lauf 10: Alset meinte 0,85 € je Stück und bekam 0,85 € für 1.500 Stück."""
        world = self.play(resale=())
        blech, funke = self.by_name["Blech"], self.by_name["Funke"]
        text = self.do(world, blech, "angebot_einstellen", gegenstand=CAKE, menge=1500, stueckpreis="0,85 €")
        self.assertIn("0,85 € je Stück, zusammen 1275,00 €", text)
        self.assertIn("verlangt 0,85 € je Stück, zusammen 1275,00 €", prompts.situation(world, funke))
        self.do(world, funke, "bieten", angebot=2, stueckpreis=0.8)
        self.assertIn("bietet 0,80 € je Stück, mehr als die eigene Grenze von 0,40 €", self.slips(world))
        self.assertIn("von dir: 0,80 € je Stück, zusammen 1200,00 €", prompts.situation(world, funke))
        self.do(world, blech, "gebot_annehmen", angebot=2, gebot=1)
        self.assertEqual(self.money(funke), 3800)
        self.assertContains(self.client.get(world.run.get_absolute_url()), "0,80\u00a0€ je Stück")
        self.do(world, blech, "angebot_einstellen", ok=False, gegenstand=CAKE, menge=500, stueckpreis=900_000_000)
