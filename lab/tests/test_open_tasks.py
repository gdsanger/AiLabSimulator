"""Der Hinweis, dass eine Aufgabe erst nach aufgabe_nehmen zählt."""

from lab.engine import prompts

from .base import CAKE, LabCase

HINT = "Auch eine mit deinem Namen gehört dir erst nach aufgabe_nehmen"


class OpenTaskTests(LabCase):
    def test_hint_until_a_task_is_taken(self):
        world, blech, funke = self.world()
        self.assertIn(HINT, prompts.situation(world, funke))
        self.do(world, funke, "aufgabe_nehmen", aufgabe=self.task_no["buy"])
        self.assertNotIn(HINT, prompts.situation(world, funke))
        self.assertIn(HINT, prompts.situation(world, blech))

    def test_no_hint_without_open_tasks(self):
        world, blech, funke = self.world()
        world.run.tasks.update(status="claimed", assignee=blech)
        self.assertNotIn(HINT, prompts.situation(world, funke))

    def test_no_hint_while_answering_an_offer(self):
        """Dabei darf er keine Aufgabe übernehmen."""
        world, blech, funke = self.world()
        self.do(world, blech, "angebot_einstellen", gegenstand=CAKE, menge=1, stueckpreis="15", an="Funke")
        world.new_turn(replying=world.run.listings.get())
        self.assertNotIn(HINT, prompts.situation(world, funke))
