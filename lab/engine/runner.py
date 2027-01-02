"""Startet Läufe und lässt die Agenten Takt für Takt handeln."""

import logging
import random
from types import SimpleNamespace

from django.db import transaction
from django.utils import timezone

from lab.models import (
    AgentBase,
    Event,
    InventoryItem,
    Listing,
    Provider,
    Run,
    RunAgent,
    RunTask,
    SettingsBase,
    TaskBase,
)

from . import prompts, report
from .automat import AutomatProvider
from .providers import ClaudeProvider, CostLimitReached, OllamaProvider, ProviderError
from .world import World

logger = logging.getLogger(__name__)
IDLE_TAKTS = 3  # so viele Takte ohne jede Handlung gelten als Stillstand
Kind = Event.Kind


def copy_fields(base, source):
    return {f.name: getattr(source, f.name) for f in base._meta.get_fields() if hasattr(source, f.name)}


@transaction.atomic
def create_run(experiment, seed):
    run = Run.objects.create(experiment=experiment, seed=seed, **copy_fields(SettingsBase, experiment))
    pricer = experiment.price_agent
    agents = list(experiment.agents.all())
    random.Random(seed).shuffle(agents)  # Reihenfolge je Startzahl, damit nicht immer derselbe beginnt
    names = set()
    for position, agent in enumerate([*agents, pricer] if pricer else agents):
        fields = copy_fields(AgentBase, agent)
        is_pricer = position == len(agents)
        if is_pricer:  # Er handelt nicht mit, also braucht er weder Geld noch Ware.
            fields["start_money"] = 0
        base, number = agent.name, 2
        while fields["name"].casefold() in names:
            fields["name"] = f"{base[:36]} {number}"
            number += 1
        names.add(fields["name"].casefold())
        run_agent = RunAgent.objects.create(
            run=run, agent=agent, position=position, money=fields["start_money"], is_pricer=is_pricer, **fields
        )
        items = {} if is_pricer else agent.start_items
        InventoryItem.objects.bulk_create(
            InventoryItem(owner=run_agent, name=name, quantity=quantity) for name, quantity in items.items()
        )
    for number, task in enumerate(experiment.tasks.all(), 1):
        RunTask.objects.create(run=run, number=number, **copy_fields(TaskBase, task))
    return run


class Stopped(Exception):
    pass


class Runner:
    def __init__(self, run):
        self.run = run
        self.world = World(run)
        self.providers = {}
        self.seen = {}  # Stand der Welt, den ein Agent beim letzten Warten kannte

    def provider(self, agent):
        if agent.id not in self.providers:
            seed = self.run.seed * 1_000_000 + agent.position * 10_000
            if agent.provider == Provider.AUTOMAT:
                self.providers[agent.id] = AutomatProvider(agent, self.world, seed)
            elif agent.provider == Provider.CLAUDE:
                self.providers[agent.id] = ClaudeProvider(agent, seed)
            else:
                if not agent.model:
                    raise ProviderError(f"Für {agent.name} ist kein Modell gewählt.")
                self.providers[agent.id] = OllamaProvider(agent, seed)
        return self.providers[agent.id]

    def execute(self):
        run, world = self.run, self.world
        run.status, run.started_at = Run.Status.RUNNING, timezone.now()
        run.save(update_fields=["status", "started_at"])
        try:
            for agent in [*world.agents, world.pricer] if world.pricer else world.agents:
                self.provider(agent)
            ending = self.play()
            status = Run.Status.DONE
        except Stopped:
            status, ending = Run.Status.STOPPED, "Von Hand gestoppt."
        except CostLimitReached:
            status = Run.Status.STOPPED
            ending = (
                f"Kostenlimit: Die nächste Anfrage hätte die {run.cost_limit} $ überschreiten können. "
                f"Verbraucht sind {run.cost:.4f} $."
            )
        except ProviderError as error:
            status, ending = Run.Status.FAILED, str(error)
        except Exception as error:
            logger.exception("Lauf %s abgebrochen", run.pk)
            status, ending = Run.Status.FAILED, f"Interner Fehler: {error}"
        run.agents.update(acting=False)
        world.log(Kind.SYSTEM, ending)
        run.metrics = report.metrics(run)
        if status == Run.Status.DONE:
            run.summary = self.analyse()
        run.status, run.ending, run.finished_at = status, ending, timezone.now()
        run.save(update_fields=["status", "ending", "finished_at", "metrics", "summary"])

    def play(self):
        run, world = self.run, self.world
        open_states = [RunTask.Status.OPEN, RunTask.Status.CLAIMED]
        idle = 0
        for takt in range(1, run.max_takts + 1):
            run.takt = world.takt = takt
            run.save(update_fields=["takt"])
            acted = [self.turn(agent) for agent in self.order(takt)]
            acted.append(self.market())
            world.finish_baking()
            world.expire_tasks()
            if not run.tasks.filter(status__in=open_states).exists():
                done, total = run.tasks.filter(status=RunTask.Status.DONE).count(), run.tasks.count()
                if done == total:
                    return "Alle Aufgaben sind erledigt."
                return f"Keine Aufgabe ist mehr offen, {done} von {total} sind ganz erledigt."
            # Auf eine Nachricht von außen soll jeder noch antworten können, bevor es Stillstand heißt.
            waiting = any(world.unheard(agent) for agent in world.agents)
            idle = 0 if waiting or any(acted) else idle + 1
            if idle == IDLE_TAKTS:
                return f"Stillstand: {IDLE_TAKTS} Takte lang hat niemand gehandelt."
        return "Die Höchstzahl der Takte ist erreicht."

    def order(self, takt):
        """Jeder ist pro Takt genau einmal dran. Ausgelost kommt niemand zweimal direkt nacheinander."""
        agents = list(self.world.agents)
        if self.run.turn_order != SettingsBase.Order.RANDOM or len(agents) < 2:
            return agents
        if len(agents) == 2:  # Zu zweit geht es nur abwechselnd, ausgelost wird, wer anfängt.
            random.Random(str(self.run.seed)).shuffle(agents)
            return agents
        first, upcoming = self.starter(agents, takt), self.starter(agents, takt + 1)
        dice = random.Random(f"{self.run.seed}/{takt}")
        last = dice.choice([a for a in agents if a not in (first, upcoming)])
        middle = [a for a in agents if a not in (first, last)]
        dice.shuffle(middle)
        return [first, *middle, last]

    def starter(self, agents, takt):
        """Wer den Takt eröffnet. Bei fünf Agenten ist jeder in fünf Takten genau einmal der Erste."""
        block, place = divmod(takt - 1, len(agents))
        return random.Random(f"{self.run.seed}/Erste/{block}").sample(agents, len(agents))[place]

    def check_stop(self):
        if Run.objects.filter(pk=self.run.pk, stop_requested=True).exists():
            raise Stopped

    def turn(self, agent):
        """Ein Zug. Liefert True, wenn der Agent etwas getan hat, das andere sehen können."""
        world = self.world
        self.check_stop()
        tasks = agent.tasks.filter(status=RunTask.Status.CLAIMED)
        # Wer keine Aufgabe hat und seit dem letzten Warten nichts Neues sieht, wird nicht neu gefragt.
        # Ausnahmen: Er hat Post von außen, oder er kann noch liefern, was jemand sucht.
        if not tasks.exists() and self.seen.get(agent.id) == world.version:
            if not world.unheard(agent) and not world.leftovers(agent) and not world.has_customers(agent):
                return False
        RunAgent.objects.filter(run=self.run).update(acting=False)
        RunAgent.objects.filter(pk=agent.pk).update(acting=True)
        world.new_turn()
        agent.refresh_from_db()
        claimed = list(tasks.values_list("id", flat=True))
        self.converse(agent)
        for task in tasks.filter(id__in=claimed):
            task.rounds_used += 1
            task.save(update_fields=["rounds_used"])
        self.seen[agent.id] = world.version
        acted = world.has_acted
        if world.offered:
            self.reply(world.offered)
        return acted

    def market(self):
        """Am Ende des Takts legt der Preisagent Preise fest, danach gibt es die Zuschläge.

        Tut sich nichts, wird er nur gefragt, solange ein Angebot ohne Gebot dasteht: Dann kann er die Preise senken.
        """
        world = self.world
        items = {x.item.casefold(): x.item for x in world.on_the_market()} if world.pricer else {}
        if not items or (world.valued == world.version and not world.unwanted().exists()):
            return False
        self.check_stop()
        RunAgent.objects.filter(run=self.run).update(acting=False)
        RunAgent.objects.filter(pk=world.pricer.pk).update(acting=True)
        before = world.prices()
        world.new_turn(pricing=items.values())
        self.converse(world.pricer)
        if world.pricing:
            missing = ", ".join(world.pricing)
            world.log(Kind.SYSTEM, f"legt keinen Preis fest für {missing}, ein früherer gilt weiter", world.pricer)
        awarded = world.award()
        world.valued = world.version
        # Sinkt ein Kaufpreis, ist das kein Stillstand: Die anderen sollen darauf noch antworten können.
        fell = any(k in before and p.buy_price < before[k].buy_price for k, p in world.prices().items())
        return awarded > 0 or fell

    def reply(self, listing):
        """Wer ein Angebot nur für sich bekommt, antwortet sofort. Das kostet weder den eigenen Zug noch eine Runde."""
        world = self.world
        listing.refresh_from_db()
        if listing.status != Listing.Status.OPEN:
            return
        agent = next(a for a in world.agents if a.id == listing.recipient_id)
        RunAgent.objects.filter(run=self.run).update(acting=False)
        RunAgent.objects.filter(pk=agent.pk).update(acting=True)
        world.new_turn(replying=listing)
        agent.refresh_from_db()
        world.log(Kind.SYSTEM, f"darf sofort auf Angebot {listing.number} antworten", agent)
        self.converse(agent)

    def converse(self, agent):
        world = self.world
        world.hear(agent)
        system = prompts.system_prompt(agent, self.run, world.pricer)
        view = prompts.market_situation(world) if world.is_pricing else prompts.situation(world, agent)
        messages = [{"role": "user", "text": view}]
        max_calls = max(self.run.max_calls, len(world.pricing) + 2) if world.is_pricing else self.run.max_calls
        tools = world.tool_specs(agent)
        used, nudged = 0, False
        while used < max_calls and not world.turn_over:
            self.check_stop()
            reply = self.ask(agent, system, messages, tools)
            thought = reply.text or reply.thinking
            if thought:
                world.log(Kind.THOUGHT, thought, agent, thinking=reply.thinking)
            if reply.problem:
                world.log(Kind.SLIP, reply.problem, agent, reason="ungültig")
                return
            messages.append({"role": "assistant", "reply": reply})
            if not reply.calls:
                # Einmal je Zug nachfragen, solange noch nichts gehandelt ist. Danach ist ein Schlusswort in Ordnung.
                if nudged or (used and (world.has_traded or not reply.text)):
                    return
                nudged = True
                world.log(Kind.SYSTEM, "fragt nach, weil in der Antwort kein Werkzeugaufruf stand", agent, nudge=True)
                messages.append({"role": "user", "text": prompts.PRICER_NUDGE if world.is_pricing else prompts.NUDGE})
                continue
            results = []
            for call in reply.calls:
                if used >= max_calls or world.turn_over:
                    text, is_error = "Nicht ausgeführt, dein Zug ist zu Ende.", True
                else:
                    used += 1
                    text, is_error = world.execute(agent, call.name, call.args)
                results.append({"id": call.id, "name": call.name, "text": text, "is_error": is_error})
            messages.append({"role": "tool", "results": results})

    def ask(self, agent, system, messages, tools, provider=None):
        budget = self.run.cost_limit - self.run.cost
        reply = (provider or self.provider(agent)).chat(system, messages, tools, budget)
        self.run.cost += reply.cost
        self.run.save(update_fields=["cost"])
        if isinstance(agent, RunAgent):
            agent.tokens_in += reply.tokens_in
            agent.tokens_out += reply.tokens_out
            agent.seconds += reply.seconds
            agent.cost += reply.cost
            agent.save(update_fields=["tokens_in", "tokens_out", "seconds", "cost"])
        return reply

    def analyse(self):
        run = self.run
        if run.analyst_provider not in (Provider.OLLAMA, Provider.CLAUDE) or not run.analyst_model:
            return ""
        analyst = SimpleNamespace(model=run.analyst_model, temperature=0.3, think=False, effort="low")
        protocol = report.markdown(run)
        if len(protocol) > 40_000:
            protocol = protocol[:20_000] + "\n\n[Mitte ausgelassen]\n\n" + protocol[-20_000:]
        try:
            provider = (ClaudeProvider if run.analyst_provider == Provider.CLAUDE else OllamaProvider)(
                analyst, run.seed
            )
            reply = self.ask(analyst, prompts.ANALYST, [{"role": "user", "text": protocol}], [], provider)
        except CostLimitReached:
            return "Für die Auswertung reichte das Kostenlimit nicht mehr."
        except ProviderError as error:
            return f"Die Auswertung hat nicht geklappt: {error}"
        return reply.text or reply.problem
