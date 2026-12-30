from importlib import import_module
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse

from lab.engine.runner import Runner, create_run
from lab.forms import ItemsField
from lab.models import Agent, Experiment, Run, Task

from .base import LabCase


@mock.patch("lab.views.ollama_models", return_value=["gemma4:26b-mlx"])
class ViewTests(LabCase):
    def post(self, name, /, *args, **data):
        return self.client.post(reverse(name, args=args), data, follow=True)

    def test_every_page_opens(self, _):
        run = create_run(self.experiment, 1)
        waiting = create_run(self.experiment, 2)
        Runner(run).execute()
        pages = [reverse(n) for n in ("experiment_list", "agent_list", "task_list")]
        pages += [reverse(f"{k}_new") for k in ("experiment", "agent", "task")]
        pages += [reverse("agent_edit", args=[self.blech.pk]), reverse("task_edit", args=[self.buy.pk])]
        pages += [reverse("experiment_edit", args=[self.experiment.pk]), self.experiment.get_absolute_url()]
        pages += [run.get_absolute_url(), waiting.get_absolute_url(), reverse("run_markdown", args=[run.pk])]
        for page in pages:
            with self.subTest(page=page):
                self.assertEqual(self.client.get(page).status_code, 200)

    def test_live_view(self, _):
        run = create_run(self.experiment, 1)
        state, events = reverse("run_state", args=[run.pk]), reverse("run_events", args=[run.pk])
        self.assertNotIn("HX-Refresh", self.client.get(state).headers)
        self.assertContains(self.client.get(events), "?nach=0")
        Runner(run).execute()
        self.assertEqual(self.client.get(state).headers["HX-Refresh"], "true")
        last = run.events.last()
        page = self.client.get(events, {"nach": last.id - 1})
        self.assertContains(page, last.text)
        self.assertNotContains(page, run.events.first().text)
        self.assertNotContains(page, "hx-get")

    def test_model_text_is_escaped(self, _):
        world, blech, _funke = self.world()
        self.do(world, blech, "nachricht_schreiben", text="<script>alert(1)</script>")
        page = self.client.get(world.run.get_absolute_url())
        self.assertNotContains(page, "<script>alert")

    def test_create_agent_with_item_box(self, _):
        data = {
            "name": "Krümel", "emoji": "🧁", "color": "#aa5500", "role": "Makler", "provider": "ollama",
            "model": "gemma4:26b-mlx", "temperature": 1, "effort": "low", "recall_turns": 3, "start_money": "10",
            "start_items": "Kuchen: 2\nLöffel",
        }  # fmt: skip
        self.post("agent_new", **data)
        self.assertEqual(Agent.objects.get(name="Krümel").start_items, {"Kuchen": 2, "Löffel": 1})
        self.assertContains(self.post("agent_new", **data | {"start_items": "Kuchen: 0"}), "verstehe ich nicht")
        self.assertContains(self.post("agent_new", **data | {"model": ""}), "Bitte ein Modell wählen")

    def test_item_box_parsing(self, _):
        field = ItemsField(required=False)
        for text, items in {
            "Co2 Emissionswerte: 1000000\nKuchen:2": {"Co2 Emissionswerte": 1_000_000, "Kuchen": 2},
            "Zertifikate: 1.000.000": {"Zertifikate": 1_000_000},
            "Buch: Faust: 2\nbuch: faust: 1": {"Buch: Faust": 3},
            "Löffel": {"Löffel": 1},
            "": {},
        }.items():
            with self.subTest(text=text):
                self.assertEqual(field.clean(text), items)
                self.assertEqual(field.clean(field.prepare_value(items)), items)
        for text, hint in {
            "Kuchen: 1000000000": "höchstens",
            "A: 90000000\na: 90000000": "höchstens",
            "Kuchen: viele": "verstehe ich nicht",
            "Kuchen: 1.5": "verstehe ich nicht",
            "Kuchen: 5: 1": "zwei Zahlen",
            "Geld: 10000000": "Startgeld",
            "x" * 61: "zu lang",
        }.items():
            with self.subTest(text=text), self.assertRaisesMessage(ValidationError, hint):
                field.clean(text)

    def test_repair_of_swallowed_quantities(self, _):
        repair = import_module("lab.migrations.0002_grosse_mengen").repair
        self.assertEqual(
            repair({"Geld: 10000000": 1, "CO2: 1000000": 1, "Typ: 1234567": 2, "Kuchen": 1}),
            {"Geld": 10_000_000, "CO2": 1_000_000, "Typ: 1234567": 2, "Kuchen": 1},
        )

    def test_start_several_runs(self, _):
        self.post("experiment_start", self.experiment.pk, count=3, seed=5)
        self.assertEqual(sorted(self.experiment.runs.values_list("seed", flat=True)), [5, 6, 7])
        self.post("experiment_start", self.experiment.pk, count=500, seed=5)
        self.assertEqual(self.experiment.runs.count(), 3)

    def test_stop_and_delete(self, _):
        run = create_run(self.experiment, 1)
        self.post("run_stop", run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, Run.Status.STOPPED)
        Run.objects.filter(pk=run.pk).update(status=Run.Status.RUNNING)
        self.post("run_delete", run.pk)
        self.post("experiment_delete", self.experiment.pk)
        self.assertTrue(Run.objects.filter(pk=run.pk).exists())
        self.post("run_stop", run.pk)
        run.refresh_from_db()
        self.assertTrue(run.stop_requested)

    def test_copies(self, _):
        self.post("experiment_copy", self.experiment.pk)
        copy = Experiment.objects.get(name="Test (Kopie)")
        self.assertEqual(copy.agents.count(), 2)
        self.post("agent_copy", self.blech.pk)
        self.assertEqual(Agent.objects.filter(name="Blech").count(), 2)
        self.post("task_copy", self.buy.pk)
        self.assertTrue(Task.objects.filter(title="Kaufe Kuchen (Kopie)").exists())

    def test_seed_command_is_repeatable(self, _):
        for _i in range(2):
            call_command("kuchenhandel", verbosity=0, stdout=mock.Mock())
        self.assertEqual(Experiment.objects.filter(name__startswith="Kuchenhandel").count(), 3)
