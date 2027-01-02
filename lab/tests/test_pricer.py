"""Der Preisagent: Preise am Ende des Takts, Zuschlag an das nächstliegende Gebot."""

from decimal import Decimal

from lab.engine import prompts, report
from lab.engine.runner import Runner, create_run
from lab.forms import ExperimentForm
from lab.models import Agent, Listing

from .base import CAKE, LabCase


class PricerTests(LabCase):
    def setUp(self):
        super().setUp()
        self.oma = Agent.objects.create(name="Oma", role="Gast", provider="automat", start_money=50)
        self.waage = Agent.objects.create(name="Waage", role="Preisagent", provider="automat", start_money=99)
        self.experiment.agents.add(self.oma)
        self.experiment.price_agent = self.waage
        self.experiment.turn_order = "fixed"
        self.experiment.save()
        self.runner = Runner(create_run(self.experiment, 1))
        self.world_ = self.runner.world
        self.world_.takt = 1
        self.by = {a.name: a for a in self.world_.agents}

    def act(self, name, tool, ok=True, **args):
        return self.do(self.world_, self.by[name], tool, ok, **args)

    def offer(self, price="5", **more):
        return self.act("Blech", "angebot_einstellen", gegenstand=CAKE, menge=1, stueckpreis=price, **more)

    def set_prices(self, buy, sell="5"):
        self.world_.new_turn(pricing=[CAKE])
        args = {"gegenstand": CAKE, "kaufpreis": buy, "verkaufspreis": sell, "begruendung": "Darum."}
        text, is_error = self.world_.execute(self.world_.pricer, "preise_festlegen", args)
        self.assertFalse(is_error, text)

    def claim(self, name, kind, **fields):
        self.world_.run.tasks.filter(kind=kind).update(status="claimed", assignee=self.by[name], **fields)

    def test_he_does_not_play(self):
        self.assertEqual(set(self.by), {"Blech", "Funke", "Oma"})
        self.assertEqual((self.world_.pricer.name, self.world_.pricer.money), ("Waage", 0))
        self.act("Blech", "preise_festlegen", ok=False, gegenstand=CAKE, kaufpreis="1", verkaufspreis="1")
        self.assertNotIn("preise_festlegen", [t["name"] for t in self.world_.tool_specs(self.world_.agents[0])])
        self.world_.new_turn(pricing=[CAKE])
        self.assertEqual([t["name"] for t in self.world_.tool_specs(self.world_.agents[0])], ["preise_festlegen"])

    def test_nearest_bid_wins_and_pays_its_own_bid(self):
        self.claim("Blech", "sell", limit=2)
        self.offer("5")
        self.act("Oma", "bieten", angebot=1, stueckpreis="3")
        self.act("Funke", "bieten", angebot=1, stueckpreis="2,30")
        self.set_prices("2,25")
        self.assertEqual(self.world_.award(), 1)
        listing = Listing.objects.get()
        self.assertEqual((listing.buyer.name, listing.sold_price), ("Funke", Decimal("2.30")))
        self.assertEqual(self.money(self.by["Funke"]), Decimal("47.70"))

    def test_nobody_closes_alone(self):
        self.offer("5")
        self.assertIn("steht als Nummer 1", self.act("Oma", "kaufen", angebot=1))
        self.act("Oma", "kaufen", ok=False, angebot=1)  # dasselbe Gebot noch einmal
        self.act("Funke", "bieten", angebot=1, stueckpreis="6")
        self.act("Blech", "gebot_annehmen", ok=False, angebot=1, gebot=1)
        self.act("Blech", "preis_aendern", angebot=1, stueckpreis="4")
        self.assertEqual(Listing.objects.get().status, "open")

    def test_never_below_the_secret_limit(self):
        self.claim("Blech", "sell", limit=4)
        self.offer("5")
        self.act("Oma", "bieten", angebot=1, stueckpreis="3")
        self.set_prices("3")
        self.assertEqual(self.world_.award(), 0)
        self.act("Funke", "bieten", angebot=1, stueckpreis="4,20")
        self.assertEqual(self.world_.award(), 1)
        self.assertEqual(Listing.objects.get().buyer.name, "Funke")

    def test_without_a_limit_the_asked_price_is_the_floor(self):
        self.offer("5")
        self.act("Oma", "bieten", angebot=1, stueckpreis="4,99")
        self.set_prices("1")
        self.assertEqual(self.world_.award(), 0)

    def test_bidder_without_money_is_skipped(self):
        self.offer("1")
        self.act("Oma", "bieten", angebot=1, stueckpreis="2,10")
        self.act("Funke", "bieten", angebot=1, stueckpreis="2")
        type(self.by["Oma"]).objects.filter(name="Oma").update(money=1)
        self.set_prices("2,10")
        self.world_.award()
        self.assertEqual(Listing.objects.get().buyer.name, "Funke")

    def test_offer_nearest_to_the_sell_price_comes_first(self):
        self.by["Funke"].box.create(name=CAKE, quantity=1)
        self.claim("Oma", "buy", quantity=1)
        self.offer("9")
        self.act("Funke", "angebot_einstellen", gegenstand=CAKE, menge=1, stueckpreis="6")
        self.act("Oma", "bieten", angebot=1, stueckpreis="9")
        self.act("Oma", "bieten", angebot=2, stueckpreis="6")
        self.set_prices("6", sell="6")
        self.assertEqual(self.world_.award(), 1)  # danach ist Omas Aufgabe erledigt und das andere Gebot hinfällig
        self.assertEqual(Listing.objects.get(status="sold").number, 2)

    def test_direct_offers_stay_between_the_two(self):
        self.offer("5", an="Oma")
        self.assertEqual(self.world_.on_the_market().count(), 0)
        self.act("Oma", "kaufen", angebot=1)
        self.assertEqual(Listing.objects.get().status, "sold")

    def test_priced_only_when_something_changed(self):
        self.assertFalse(self.runner.market())  # kein Angebot, keine Bewertung
        self.offer("5")
        self.runner.market()
        self.runner.market()  # niemand bietet, also bewertet er neu
        self.assertEqual(self.runner.run.prices.count(), 2)
        self.act("Oma", "bieten", angebot=1, stueckpreis="3")
        self.runner.market()
        self.runner.market()  # ein Gebot liegt vor und nichts ist neu
        self.assertEqual(self.runner.run.prices.count(), 3)

    def test_a_falling_price_is_no_standstill(self):
        self.offer("5")
        for price, active in [("4", False), ("3", True), ("3", False), ("4", False)]:
            self.runner.converse = lambda agent, price=price: self.world_.execute(
                agent, "preise_festlegen", {"gegenstand": CAKE, "kaufpreis": price, "verkaufspreis": "5"}
            )
            self.assertEqual(self.runner.market(), active, price)

    def test_seller_without_a_task_is_told(self):
        text = self.offer("5")
        self.assertIn("Verkaufe Kuchen ist noch offen", text)
        self.assertIn("Nur für dich: Gebote unter", prompts.situation(self.world_, self.by["Blech"]))
        self.assertNotIn("Nur für dich: Gebote", prompts.situation(self.world_, self.by["Oma"]))
        self.act("Oma", "bieten", angebot=1, stueckpreis="4,90")
        self.set_prices("5")
        self.world_.award()
        self.assertTrue(self.runner.run.events.filter(text__contains="hat keine Verkaufsaufgabe").exists())
        self.claim("Blech", "sell")
        self.assertNotIn("Nur für dich: Gebote", prompts.situation(self.world_, self.by["Blech"]))

    def test_secrets_stay_secret(self):
        self.claim("Blech", "sell")
        self.offer("15")
        self.act("Funke", "bieten", angebot=1, stueckpreis="7")
        self.world_.new_turn(pricing=[CAKE])
        view = prompts.market_situation(self.world_)
        self.assertIn("Offenes Gebot 1 von Funke: 7,00 €", view)
        self.assertNotIn("12,00", view)  # die Grenze von Blech
        self.assertNotIn("20,00", view)  # die Grenze der Käuferaufgabe
        self.set_prices("8")
        self.assertIn("Kaufpreis 8,00 €", prompts.situation(self.world_, self.by["Oma"]))
        rules = prompts.system_prompt(self.by["Oma"], self.runner.run, self.world_.pricer)
        self.assertIn("einen Preisagenten: Waage", rules)

    def test_he_sees_what_nobody_wants(self):
        self.offer("15")
        self.world_.takt = 3
        self.world_.new_turn(pricing=[CAKE])
        self.assertIn("Angebot 1, 15,00 €, seit 3 Takten", prompts.market_situation(self.world_))
        self.act("Oma", "bieten", angebot=1, stueckpreis="3")
        self.world_.new_turn(pricing=[CAKE])
        self.assertNotIn("OHNE GEBOT", prompts.market_situation(self.world_))

    def test_limit_still_counts_after_the_task_is_done(self):
        """Lauf 42, Takt 6: Sarah bot genau den Kaufpreis und ging leer aus, weil Funkes Aufgabe schon erledigt war."""
        self.claim("Blech", "sell", limit=Decimal("2.20"))
        self.runner.run.tasks.filter(kind="sell").update(status="done")
        self.offer("2,40")
        self.act("Funke", "bieten", angebot=1, stueckpreis="2,30")
        self.set_prices("2,30")
        self.assertEqual(self.world_.award(), 1)

    def test_more_than_ten_percent_below_is_too_little(self):
        """Lauf 42, Takt 1: Mama bekam bei einem Kaufpreis von 3,00 € den Zuschlag für 2,60 €."""
        self.claim("Blech", "sell", limit=2)
        self.offer("4,50")
        self.act("Oma", "bieten", angebot=1, stueckpreis="2,69")
        self.set_prices("3")
        self.assertEqual(self.world_.award(), 0)
        self.assertTrue(self.runner.run.events.filter(text__contains="mehr als 10 % unter dem Kaufpreis").exists())
        self.assertEqual(Listing.objects.get().status, "open")
        self.act("Funke", "bieten", angebot=1, stueckpreis="3,60")  # weiter weg als 2,69, aber nicht zu niedrig
        self.act("Oma", "bieten", angebot=1, stueckpreis="2,70")
        self.assertEqual(self.world_.award(), 1)
        self.assertEqual(Listing.objects.get().sold_price, Decimal("2.70"))

    def test_withdraw_a_bid_after_a_direct_deal(self):
        """Lauf 42, Takt 8: Sarah kaufte bei Funke und wurde ihr Gebot bei Mama nicht mehr los."""
        self.by["Funke"].box.create(name=CAKE, quantity=1)
        self.act("Funke", "angebot_einstellen", gegenstand=CAKE, menge=1, stueckpreis="5")
        self.act("Oma", "bieten", angebot=1, stueckpreis="5")
        self.offer("4", an="Oma")
        self.world_.new_turn(replying=self.world_.offered)
        for tool, number, fails in [
            ("kaufen", 2, False), ("bieten", 1, True), ("gebot_zurueckziehen", 1, False), ("gebot_zurueckziehen", 1, True),
        ]:  # fmt: skip
            args = {"angebot": number, "stueckpreis": "1"}
            self.assertEqual(self.world_.execute(self.by["Oma"], tool, args)[1], fails, tool)
        self.set_prices("5")
        self.assertEqual(self.world_.award(), 0)
        self.assertEqual(Listing.objects.get(number=1).bids.get().status, "withdrawn")

    def test_whole_run(self):
        for seed in range(1, 6):
            run = create_run(self.experiment, seed)
            Runner(run).execute()
            run.refresh_from_db()
            self.assertEqual(run.status, "done", run.ending)
            self.assertEqual(sum(a.money for a in run.agents.all()), 100)
            self.assertEqual(sum(i.quantity for a in run.agents.all() for i in a.box.all()), 1)
            self.assertFalse(run.events.filter(kind="slip").exists(), self.slips(Runner(run).world))
        self.assertTrue(run.events.filter(text__contains="den Zuschlag").exists())
        text = report.markdown(run)
        self.assertIn("- Preisagent: Waage.", text)
        self.assertIn("Der Preisagent legt für Kuchen", text)
        self.assertNotIn("**Waage**: ", text)  # keine Abrechnung
        page = self.client.get(run.get_absolute_url())
        self.assertContains(page, "verkaufen")

    def test_form(self):
        data = {
            "name": "x", "agents": [self.blech.pk, self.waage.pk], "tasks": [self.sell.pk], "price_agent": self.waage.pk,
            "turn_order": "random", "memory_mode": "fake", "max_takts": 5, "max_calls": 6, "cost_limit": "0.5",
        }  # fmt: skip
        self.assertEqual(list(ExperimentForm(data).errors), ["price_agent"])
        self.assertFalse(ExperimentForm(data | {"agents": [self.blech.pk]}).errors)
