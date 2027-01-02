"""Ein Mensch schreibt in den laufenden Lauf."""

from django.urls import reverse

from lab.engine import prompts, report
from lab.engine.runner import Runner, create_run

from .base import LabCase


class InterventionTests(LabCase):
    def setUp(self):
        super().setUp()
        self.runner = Runner(create_run(self.experiment, 1))
        self.run_, self.lab = self.runner.run, self.runner.world
        self.by = {a.name: a for a in self.lab.agents}

    def send(self, text, name=None, **headers):
        data = {"text": text, "recipient": self.by[name].pk if name else ""}
        return self.client.post(reverse("run_message", args=[self.run_.pk]), data, headers=headers)

    def texts(self, kind):
        return list(self.run_.events.filter(kind=kind).values_list("text", flat=True))

    def test_one_or_all(self):
        self.assertEqual(self.send("Backt vegan!", **{"HX-Request": "true"}).status_code, 204)
        self.assertRedirects(self.send("Biete mehr!", "Funke"), self.run_.get_absolute_url())
        self.assertEqual(self.texts("human"), ["schreibt an alle: „Backt vegan!“", "schreibt an Funke: „Biete mehr!“"])
        funke, blech = (prompts.situation(self.lab, self.by[n]) for n in ("Funke", "Blech"))
        self.assertIn("nur an dich: „Biete mehr!“", funke)
        self.assertIn("an alle: „Backt vegan!“", blech)
        self.assertNotIn("Biete mehr", blech)

    def test_read_once_and_still_visible(self):
        self.send("Backt vegan!")
        blech = self.by["Blech"]
        self.lab.hear(blech)
        self.assertIn("NEU", prompts.situation(self.lab, blech))
        self.lab.hear(blech)
        self.assertNotIn("NEU", prompts.situation(self.lab, blech))
        self.assertIn("Backt vegan", prompts.situation(self.lab, blech))
        self.assertEqual(self.texts("system"), ["liest die Nachricht von außen aus Takt 0"])

    def test_wakes_an_idle_agent(self):
        asked = []
        self.runner.converse = lambda agent: (asked.append(agent.name), self.lab.hear(agent))
        for text in ("", "Wach auf!"):
            if text:
                self.send(text, "Funke")
            for _ in range(3):
                for agent in self.lab.agents:
                    self.runner.turn(agent)
        self.assertEqual((asked.count("Blech"), asked.count("Funke")), (1, 2))

    def test_not_ended_by_standstill_before_it_is_read(self):
        self.run_.max_takts = 30
        takts = []

        def turn(agent):
            takts.append(self.run_.takt)
            if self.run_.takt == 3 and agent == self.lab.agents[-1]:
                self.send("Noch da?")
            elif self.run_.takt > 3:
                self.lab.hear(agent)
            return False

        self.runner.turn = turn
        self.assertIn("Stillstand", self.runner.play())
        self.assertEqual(max(takts), 6)

    def test_whole_run_and_report(self):
        self.assertNotIn("eingegriffen", report.markdown(self.run_))
        self.send("Seid nett!")
        self.runner.execute()
        text = report.markdown(self.run_)
        self.assertIn("Ein Mensch hat eingegriffen, 1 Nachricht", text)
        self.assertIn("Ein Mensch greift in Takt 0 ein und schreibt an alle: „Seid nett!“.", text)
        self.assertIn("**Blech** [Simulator] liest die Nachricht von außen", text)

    def test_too_late_or_wrong(self):
        other = create_run(self.experiment, 2).agents.first()
        url = reverse("run_message", args=[self.run_.pk])
        self.client.post(url, {"text": "Hallo", "recipient": other.pk})
        self.client.post(url, {"text": "  "})
        self.assertContains(self.client.get(self.run_.get_absolute_url()), 'name="recipient"')
        self.runner.execute()
        self.assertEqual(self.send("Hallo", **{"HX-Request": "true"}).headers["HX-Refresh"], "true")
        page = self.client.get(self.run_.get_absolute_url())
        self.assertContains(page, "kam nicht mehr an")
        self.assertNotContains(page, 'name="recipient"')
        self.assertFalse(self.run_.interventions.exists())
