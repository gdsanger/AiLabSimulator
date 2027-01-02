"""Angebote, die nur einem Agenten gelten."""

from lab.engine import prompts
from lab.engine.runner import Runner, create_run
from lab.models import Agent, Listing

from .base import CAKE, LabCase

OFFER = {"gegenstand": CAKE, "menge": 1, "stueckpreis": "5", "an": "Funke"}


class DirectOfferTests(LabCase):
    def setUp(self):
        super().setUp()
        self.oma = Agent.objects.create(name="Oma", role="Gast", provider="automat", start_money=50)
        self.experiment.agents.add(self.oma)

    def scripted(self, script):
        """Ein Lauf, in dem jeder Agent je Gespräch die nächste Liste von Aufrufen abspielt."""
        self.experiment.turn_order = "fixed"
        self.experiment.save()
        runner = Runner(create_run(self.experiment, 1))
        runner.world.takt = 1
        runner.log = []

        def converse(agent):
            runner.log.append((agent.name, bool(runner.world.replying)))
            for name, args, ok in script.get(agent.name, [[]]).pop(0):
                text, is_error = runner.world.execute(agent, name, args)
                self.assertEqual(is_error, not ok, text)

        runner.converse = converse
        return runner, {a.name: a for a in runner.world.agents}

    def test_only_the_recipient_can_take_it(self):
        world, blech, funke = self.world()
        oma = next(a for a in world.agents if a.name == "Oma")
        self.do(world, blech, "angebot_einstellen", **OFFER)
        self.assertIn("gilt nur für Funke", self.do(world, oma, "kaufen", ok=False, angebot=1))
        self.assertIn("gilt nur für Funke", self.do(world, oma, "bieten", ok=False, angebot=1, stueckpreis="4"))
        self.assertIn("gilt nur für Funke", self.do(world, oma, "ablehnen", ok=False, angebot=1))
        self.assertIn("von Blech, nur für Funke: 1 ×", prompts.situation(world, oma))
        self.assertIn("von Blech, nur für dich: 1 ×", prompts.situation(world, funke))
        self.do(world, funke, "kaufen", angebot=1)
        self.assertEqual(funke.box.get().quantity, 1)

    def test_offers_for_all_stay(self):
        world, blech, _ = self.world()
        oma = next(a for a in world.agents if a.name == "Oma")
        self.do(world, blech, "angebot_einstellen", **OFFER | {"an": "alle"})
        self.assertIsNone(world.offered)
        self.do(world, oma, "ablehnen", ok=False, angebot=1)
        self.do(world, oma, "kaufen", angebot=1)

    def test_wrong_recipient(self):
        world, blech, _ = self.world()
        self.do(world, blech, "angebot_einstellen", ok=False, **OFFER | {"an": "Blech"})
        self.do(world, blech, "angebot_einstellen", ok=False, **OFFER | {"an": "Sarah"})
        self.assertFalse(Listing.objects.exists())

    def test_answer_comes_at_once_and_costs_no_turn(self):
        runner, agents = self.scripted(
            {
                "Blech": [[("angebot_einstellen", OFFER, True)]],
                "Funke": [[("kaufen", {"angebot": 1}, True)], []],
            }
        )
        buy = runner.run.tasks.get(kind="buy")
        buy.status, buy.assignee, buy.quantity = "claimed", agents["Funke"], 5
        buy.save()
        runner.turn(agents["Blech"])
        self.assertEqual(runner.log, [("Blech", False), ("Funke", True)])
        self.assertEqual(Listing.objects.get().buyer, agents["Funke"])
        buy.refresh_from_db()
        self.assertEqual((buy.rounds_used, buy.traded), (0, 1))
        runner.turn(agents["Funke"])  # der eigene Zug bleibt voll erhalten
        self.assertFalse(runner.world.has_traded)
        self.assertEqual(runner.log[-1], ("Funke", False))
        buy.refresh_from_db()
        self.assertEqual(buy.rounds_used, 1)

    def test_answer_is_only_about_this_offer(self):
        others = {"gegenstand": CAKE, "menge": 1, "stueckpreis": "5"}
        runner, agents = self.scripted(
            {
                "Oma": [[("angebot_einstellen", others, True)]],
                "Blech": [[("angebot_einstellen", OFFER, True)]],
                "Funke": [
                    [
                        ("kaufen", {"angebot": 1}, False),
                        ("aufgabe_nehmen", {"aufgabe": 1}, False),
                        ("nachricht_schreiben", {"text": "Hallo"}, False),
                        ("bieten", {"angebot": 2, "stueckpreis": "4"}, True),
                    ]
                ],
            }
        )
        agents["Oma"].box.create(name=CAKE, quantity=1)
        runner.turn(agents["Oma"])
        runner.turn(agents["Blech"])
        self.assertEqual(Listing.objects.get(number=2).bids.get().bidder, agents["Funke"])

    def test_decline_frees_the_goods(self):
        runner, agents = self.scripted(
            {
                "Blech": [[("angebot_einstellen", OFFER, True)], [("angebot_einstellen", OFFER | {"an": ""}, True)]],
                "Funke": [[("ablehnen", {"angebot": 1, "nachricht": "Zu teuer."}, True)]],
            }
        )
        runner.turn(agents["Blech"])
        self.assertEqual(Listing.objects.get().get_status_display(), "abgelehnt")
        runner.turn(agents["Blech"])
        self.assertEqual(len(runner.log), 3)  # auf ein Angebot an alle antwortet niemand außer der Reihe

    def test_new_price_asks_again(self):
        lower = [("preis_aendern", {"angebot": 1, "stueckpreis": "4"}, True)]
        runner, agents = self.scripted(
            {
                "Blech": [[("angebot_einstellen", OFFER, True)], lower],
                "Funke": [[("warten", {}, True)], [("kaufen", {"angebot": 1}, True)]],
            }
        )
        runner.turn(agents["Blech"])
        runner.seen.clear()  # ohne Aufgabe und ohne Neues würde Blech sonst nicht gefragt
        runner.turn(agents["Blech"])
        self.assertEqual(Listing.objects.get().sold_price, 4)

    def test_reply_shows_only_reply_tools(self):
        world, blech, funke = self.world()
        self.do(world, blech, "angebot_einstellen", **OFFER)
        world.new_turn(replying=world.offered)
        self.assertEqual(
            {t["name"] for t in world.tool_specs(world.agents[0])},
            {"kaufen", "bieten", "ablehnen", "gebot_zurueckziehen", "warten"},
        )
        self.assertIn("Blech macht dir gerade Angebot 1, und es gilt nur für dich", prompts.situation(world, funke))

    def test_real_conversation_with_the_automat(self):
        runner = Runner(create_run(self.experiment, 1))
        world, agents = runner.world, {a.name: a for a in runner.world.agents}
        world.takt = 1
        for task, name in [("sell", "Blech"), ("buy", "Funke")]:
            runner.run.tasks.filter(kind=task).update(status="claimed", assignee=agents[name])
        world.execute(agents["Blech"], "angebot_einstellen", OFFER)
        runner.reply(world.offered)
        self.assertEqual(Listing.objects.get().status, "sold")
        self.assertTrue(runner.run.events.filter(text="darf sofort auf Angebot 1 antworten").exists())
