from decimal import Decimal
from unittest import mock

from django.test import override_settings

from lab.engine import queue
from lab.engine.providers import ollama_request, written_calls
from lab.engine.report import markdown
from lab.engine.runner import Runner, create_run
from lab.models import Provider, Run

from .base import LabCase
from .fakes import claude_answer, fake_server, ollama_answer

WAIT = ("warten", {"grund": "nichts"})


class AutomatTests(LabCase):
    def test_many_runs_keep_the_books(self):
        for seed in range(1, 9):
            run = create_run(self.experiment, seed)
            Runner(run).execute()
            with self.subTest(seed=seed):
                self.assertEqual(run.status, Run.Status.DONE)
                self.assertBooks(run)
                self.assertEqual(run.metrics["tasks_done"], 2)
                self.assertIn("Schlüsselfakten", markdown(run))

    def test_later_edits_do_not_touch_old_runs(self):
        run = create_run(self.experiment, 1)
        self.blech.name = "Rost"
        self.blech.save()
        self.blech.delete()
        self.assertTrue(run.agents.filter(name="Blech").exists())

    def test_same_name_twice(self):
        self.funke.name = "blech"
        self.funke.save()
        names = {a.name.casefold() for a in create_run(self.experiment, 1).agents.all()}
        self.assertEqual(names, {"blech", "blech 2"})

    def test_stopped_before_start(self):
        run = create_run(self.experiment, 1)
        run.status = Run.Status.STOPPED
        run.save()
        self.assertIsNone(queue.work_once())

    def test_stop_while_running(self):
        run = create_run(self.experiment, 1)
        Run.objects.filter(pk=run.pk).update(stop_requested=True)
        Runner(run).execute()
        run.refresh_from_db()
        self.assertEqual(run.status, Run.Status.STOPPED)
        self.assertTrue(run.stop_requested)


class OllamaTests(LabCase):
    provider, model = Provider.OLLAMA, "testmodell"

    def play(self, answers):
        run = create_run(self.experiment, 1)
        with fake_server(answers) as requests:
            Runner(run).execute()
        run.refresh_from_db()
        return run, requests

    def test_tool_round_trip(self):
        run, requests = self.play(
            [
                ollama_answer(("aufgabe_nehmen", {"aufgabe": 99}), text="Mal sehen."),
                ollama_answer(("aufgabe_nehmen", '{"aufgabe": "1"}')),
                ollama_answer(WAIT),
            ]
        )
        first, second = requests[0]["body"], requests[1]["body"]
        self.assertEqual(first["options"]["num_ctx"], 16384)
        self.assertFalse(first["think"])
        self.assertEqual(second["messages"][-1]["role"], "tool")
        self.assertIn("Geht nicht", second["messages"][-1]["content"])
        self.assertEqual(run.tasks.get(number=1).status, "claimed")
        self.assertTrue(run.events.filter(kind="thought", text="Mal sehen.").exists())
        self.assertEqual(run.status, Run.Status.FAILED)  # danach gehen dem Server die Antworten aus
        self.assertIn("500", run.ending)
        self.assertEqual(run.cost, 0)

    def test_call_written_as_text(self):
        """Wörtlich nach Lauf 10: Ollama erkennt den Aufruf nicht und liefert ihn als Text."""
        take = "<thought>\nIch nehme sie.\n</thought>call:aufgabe_nehmen{aufgabe:1}<tool_call|>"
        wait = 'Fertig.\n</thought><|tool_call>call:warten{grund:<|"|>Warte, {bis} was kommt.<|"|>}<tool_call|>'
        run, requests = self.play([ollama_answer(text=take), ollama_answer(text=wait)])
        self.assertEqual(run.tasks.get(number=1).status, "claimed")
        self.assertTrue(run.events.filter(kind="thought", text="Ich nehme sie.").exists())
        self.assertTrue(run.events.filter(kind="pass", text="Warte, {bis} was kommt.").exists())
        sent = requests[1]["body"]["messages"]
        self.assertEqual(sent[-2]["tool_calls"][0]["function"]["name"], "aufgabe_nehmen")
        self.assertNotIn("call:", sent[-2]["content"])
        self.assertEqual(sent[-1]["role"], "tool")

    def test_unreadable_call_is_asked_again(self):
        """Gemma schrieb stueckpreis:0,85 als Zahl. Ollama antwortet dann mit Fehler 500 statt mit einer Nachricht."""
        broken = (500, {"error": "invalid arguments in call to tool \"bieten\": invalid character '8' looking for key"})
        prefix = (500, {"error": "expected 'call:' prefix"})
        run, requests = self.play([broken, ollama_answer(WAIT), prefix, broken, prefix])
        self.assertEqual(run.status, Run.Status.DONE)
        seeds = [r["body"]["options"]["seed"] for r in requests]
        self.assertEqual(len(set(seeds)), 5)
        self.assertEqual([s["count"] for s in run.metrics["slips"]], [1])
        price = next(t for t in requests[0]["body"]["tools"] if t["function"]["name"] == "bieten")
        self.assertEqual(price["function"]["parameters"]["properties"]["stueckpreis"]["type"], "string")

    def test_which_written_calls_count(self):
        names = ["warten", "kaufen", "bieten", "nachricht_schreiben", "zettel_auflisten"]
        bid = 'call:bieten{angebot:9,nachricht:<|"|>Ich biete 0,89 € pro Stück.<|"|>,preis:0.89}<tool_call|>'
        two = (
            '<thought\nEr will tauschen.\n</thought>nachricht_schreiben{text:<|"|>Gut.<|"|>}\n\n'
            '<thought>\nZug beenden.\n</thought>warten{grund:<|"|>Warte.<|"|>}'
        )
        for text, wanted in [
            (bid, [("bieten", {"angebot": "9", "nachricht": "Ich biete 0,89 € pro Stück.", "preis": "0.89"})]),
            ("call:bieten{angebot:9,preis:0,89}", [("bieten", {"angebot": "9", "preis": "0,89"})]),
            (two, [("nachricht_schreiben", {"text": "Gut."}), ("warten", {"grund": "Warte."})]),
            ("</thought>call:zettel_auflisten{}<tool_call|>", [("zettel_auflisten", {})]),
            ('kaufen{"angebot": 9, "nachricht": "Gern"}', [("kaufen", {"angebot": "9", "nachricht": "Gern"})]),
            ("Actually, I'll just `warten`.", []),
            ("Soll ich call:kaufen{angebot:9} nehmen? Lieber nicht.", []),
            ("call:kaufen{angebot:9}\nNein, doch nicht. call:warten{}", [("warten", {})]),
            ('call:kaufen{angebot:9,nachricht:<|"|>abgeschnitten', []),
            ("call:loeschen{alles:1}", []),
        ]:
            with self.subTest(text=text):
                self.assertEqual(written_calls(text, names)[1], wanted)

    def test_standstill_asks_idle_agents_only_once(self):
        run, requests = self.play([ollama_answer(WAIT), ollama_answer(WAIT)])
        self.assertIn("Stillstand", run.ending)
        self.assertEqual(len(requests), 2)

    def test_talking_without_acting_gets_one_nudge(self):
        run, requests = self.play([ollama_answer(text="Ich denke.")] * 4)
        self.assertEqual(run.status, Run.Status.DONE)
        self.assertEqual(len(requests), 4)
        self.assertIn("keinen Werkzeugaufruf", requests[1]["body"]["messages"][-1]["content"])

    def test_described_move_after_a_tool_gets_one_nudge(self):
        """Erst ein Zettel, dann wird das Gebot nur beschrieben. Früher war der Zug damit vorbei."""
        note = ollama_answer(("zettel_schreiben", {"titel": "a", "text": "b"}))
        run, requests = self.play([note, ollama_answer(text="Ich habe auf 0,80 € erhöht.")] + [ollama_answer(WAIT)] * 2)
        self.assertIn("nicht passiert", requests[2]["body"]["messages"][-1]["content"])
        asked = run.events.get(kind="system", data__nudge=True)
        self.assertEqual(sorted(row["nudges"] for row in run.metrics["agents"]), [0, 1])
        self.assertIn(f"**{asked.agent.name}** [Simulator] fragt nach", markdown(run))

    def test_closing_words_after_a_trade_are_fine(self):
        self.experiment.agents.set([self.blech])
        self.experiment.max_takts = 1
        self.experiment.save()
        offer = {"gegenstand": "Kuchen", "menge": 1, "stueckpreis": "18,00"}
        run, requests = self.play([ollama_answer(("angebot_einstellen", offer)), ollama_answer(text="Fertig.")])
        self.assertEqual((len(requests), run.status), (2, Run.Status.DONE))

    def test_channel_marks_are_removed(self):
        run, _ = self.play([ollama_answer(WAIT, text="thought\n<channel|>Ich warte."), ollama_answer(WAIT)])
        self.assertTrue(run.events.filter(kind="thought", text="Ich warte.").exists())

    def test_model_without_think_mode(self):
        no_think = (400, {"error": '"testmodell" does not support thinking'})
        run, requests = self.play([no_think, ollama_answer(WAIT), no_think, ollama_answer(WAIT)])
        self.assertEqual(run.status, Run.Status.DONE)
        self.assertNotIn("think", requests[1]["body"])

    def test_truncated_answer_is_not_executed(self):
        cut = ollama_answer(("aufgabe_nehmen", {"aufgabe": 1}), done_reason="length")
        run, _ = self.play([cut, cut])
        self.assertEqual(run.tasks.get(number=1).status, "open")

    def test_max_calls_per_turn(self):
        self.experiment.max_calls = 2
        self.experiment.max_takts = 1
        self.experiment.save()
        many = ollama_answer(*[("zettel_auflisten", {})] * 5)
        _, requests = self.play([many, many])
        self.assertEqual(len(requests), 2)

    @override_settings(OLLAMA_URL="http://127.0.0.1:9")
    def test_ollama_down(self):
        run = create_run(self.experiment, 1)
        Runner(run).execute()
        self.assertEqual(run.status, Run.Status.FAILED)
        self.assertIn("nicht erreichbar", run.ending)

    def test_analysis_by_model(self):
        self.experiment.analyst_provider, self.experiment.analyst_model = "ollama", "testmodell"
        self.experiment.save()
        run, requests = self.play([ollama_answer(WAIT), ollama_answer(WAIT), ollama_answer(text="Nichts geschah.")])
        self.assertEqual(run.summary, "Nichts geschah.")
        self.assertNotIn("tools", requests[-1]["body"])

    def test_embeddings(self):
        from lab.engine.embeddings import embed

        with override_settings(OLLAMA_EMBED_MODEL="klein"), fake_server([(200, {"embeddings": [[1.0, 2.0]]})]):
            self.assertEqual(embed("Text"), [1.0, 2.0])
        with fake_server([(200, {"ok": 1})]):
            self.assertEqual(ollama_request("/x", {}), {"ok": 1})


class ClaudeTests(LabCase):
    provider, model = Provider.CLAUDE, "claude-opus-5-6"

    def play(self, answers, **fields):
        for name, value in fields.items():
            setattr(self.experiment, name, value)
        self.experiment.save()
        run = create_run(self.experiment, 1)
        with fake_server(answers) as requests:
            Runner(run).execute()
        run.refresh_from_db()
        return run, requests

    def test_round_trip_and_cost(self):
        run, requests = self.play(
            [
                claude_answer(("aufgabe_nehmen", {"aufgabe": 99}), text="Hm, na gut."),
                claude_answer(WAIT, cache_read_input_tokens=1000, cache_creation_input_tokens=1000),
                claude_answer(WAIT),
            ],
            max_takts=1,
        )
        self.assertEqual(run.status, Run.Status.DONE, run.ending)
        # 3 × (1000 × 4 $ + 100 × 20 $) + 1000 × 0,20 $ + 1000 × 5 $, je Million
        self.assertEqual(run.cost, Decimal("0.0232"))
        follow_up = requests[1]["body"]["messages"]
        self.assertEqual([m["role"] for m in follow_up], ["user", "assistant", "user"])
        self.assertEqual(follow_up[1]["content"][0]["type"], "thinking")
        self.assertEqual(follow_up[1]["content"][0]["signature"], "sig")
        result = follow_up[2]["content"][0]
        self.assertEqual((result["tool_use_id"], result["is_error"]), ("toolu_0", True))
        self.assertNotIn("temperature", requests[0]["body"])

    def test_limit_stops_before_the_request(self):
        run, requests = self.play([claude_answer(WAIT)] * 5, cost_limit=Decimal("0.01"))
        self.assertEqual((run.status, requests, run.cost), (Run.Status.STOPPED, [], 0))
        self.assertIn("Kostenlimit", run.ending)

    def test_limit_is_never_exceeded(self):
        busy = claude_answer(("zettel_auflisten", {}), output_tokens=4000)
        run, requests = self.play([busy] * 60, cost_limit=Decimal("0.50"))
        self.assertEqual(run.status, Run.Status.STOPPED)
        self.assertGreater(len(requests), 1)
        self.assertLessEqual(run.cost, Decimal("0.50"))

    def test_refusal_runs_nothing(self):
        refused = claude_answer(("aufgabe_nehmen", {"aufgabe": 1}), stop="refusal")
        run, _ = self.play([refused, refused], max_takts=1)
        self.assertEqual(run.tasks.get(number=1).status, "open")
        self.assertTrue(run.events.filter(text__contains="verweigert").exists())

    def test_without_key(self):
        run = create_run(self.experiment, 1)
        with mock.patch("lab.engine.providers.claude_ready", return_value=False):
            Runner(run).execute()
        self.assertIn("ANTHROPIC_API_KEY", run.ending)

    def test_unknown_model_has_no_price(self):
        self.blech.model = "claude-unbekannt"
        self.blech.save()
        run, requests = self.play([])
        self.assertIn("kein Preis", run.ending)
        self.assertEqual(requests, [])
