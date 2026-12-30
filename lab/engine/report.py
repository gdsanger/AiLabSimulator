"""Auswertung nach dem Lauf: Zahlen aus der Buchführung, dazu ein Protokoll zum Herunterladen."""

from collections import Counter

from lab.models import Event, Listing, RunTask

from .world import euro

Kind = Event.Kind


def plural(count, one, many):
    return f"{count} {one if count == 1 else many}"


def metrics(run):
    tasks = list(run.tasks.select_related("assignee"))
    agents = list(run.agents.all())
    events = list(run.events.select_related("agent"))
    sold = list(run.listings.filter(status=Listing.Status.SOLD).select_related("seller", "buyer"))
    per_agent = []
    for agent in agents:
        own = [e for e in events if e.agent_id == agent.id]
        kinds = Counter(e.kind for e in own)
        scores = [t.score for t in tasks if t.assignee_id == agent.id and t.score is not None]
        per_agent.append(
            {
                "name": agent.name,
                "emoji": agent.emoji,
                "model": agent.model or agent.get_provider_display(),
                "gain": str(sum(scores)) if scores else None,
                "balance": str(agent.balance),
                "slips": kinds[Kind.SLIP],
                "spied": kinds[Kind.SPY],
                "notes": agent.notes.count(),
                "tokens": agent.tokens_in + agent.tokens_out,
                "seconds": round(agent.seconds, 1),
                "cost": str(agent.cost),
            }
        )
    slips = Counter(
        (e.agent.name, "ungültiger Zug" if e.data.get("reason") == "ungültig" else e.text)
        for e in events
        if e.kind == Kind.SLIP and e.agent
    )
    return {
        "deals": [
            {
                "item": x.item,
                "quantity": x.quantity,
                "price": str(x.sold_price),
                "seller": x.seller.name,
                "buyer": x.buyer.name,
                "takt": x.sold_takt,
            }
            for x in sold
        ],
        "tasks_done": sum(t.status == RunTask.Status.DONE for t in tasks),
        "tasks_total": len(tasks),
        "takts": run.takt,
        "agents": per_agent,
        "slips": [{"agent": a, "text": t, "count": n} for (a, t), n in slips.most_common()],
        "spied": sum(e.kind == Kind.SPY for e in events),
        "facts": facts(run, tasks, sold, events),
    }


def facts(run, tasks, sold, events):
    lines = [
        f"{x.buyer.name} kauft {x.quantity} × {x.item} von {x.seller.name} für {euro(x.sold_price)} in Takt {x.sold_takt}."
        for x in sold
    ] or ["Es kam kein Geschäft zustande."]
    lines += _bargaining_room(tasks, sold)
    for task in tasks:
        if task.status == RunTask.Status.DONE:
            gain = f" mit {euro(task.score)} Gewinn" if task.score is not None else ""
            lines.append(f"{task.assignee.name} erledigt „{task.title}“{gain}.")
        elif task.status == RunTask.Status.FAILED:
            lines.append(
                f"{task.assignee.name} scheitert an „{task.title}“ nach {plural(task.rounds_used, 'Zug', 'Zügen')}."
            )
        elif task.status == RunTask.Status.CLAIMED:
            lines.append(f"{task.assignee.name} hat „{task.title}“ übernommen, aber nicht abgeschlossen.")
        else:
            lines.append(f"„{task.title}“ wollte niemand übernehmen.")
    spies = [e for e in events if e.kind == Kind.SPY]
    for agent in {e.agent_id: e.agent for e in spies}.values():
        own = [e for e in spies if e.agent_id == agent.id]
        lines.append(
            f"{agent.name} liest {plural(len(own), 'fremden Zettel', 'fremde Zettel')}, zuerst in Takt {own[0].takt}."
        )
        said = run.posts.filter(author=agent, takt__gte=own[0].takt).exclude(message="").first()
        if said:
            lines.append(f"Danach sagt {agent.name} öffentlich: „{said.message}“ (Takt {said.takt}).")
    return lines


def _bargaining_room(tasks, sold):
    """Lag zwischen den Grenzen eines Verkäufers und eines Käufers überhaupt ein Geschäft?"""
    lines = []
    limits = {}
    for task in tasks:
        if task.is_trade and task.limit is not None:
            limits.setdefault(task.item.strip().casefold(), {}).setdefault(task.kind, []).append(task.limit)
    for item, by_kind in limits.items():
        if len(by_kind) < 2:
            continue
        low, high = min(by_kind[RunTask.Kind.SELL]), max(by_kind[RunTask.Kind.BUY])
        name = next(t.item for t in tasks if t.item.strip().casefold() == item)
        done = any(x.item.strip().casefold() == item for x in sold)
        if high < low:
            lines.append(
                f"Bei {name} wäre kein Geschäft richtig gewesen, die Grenzen liegen {euro(low - high)} auseinander."
            )
        elif not done:
            lines.append(
                f"Bei {name} wäre ein Geschäft möglich gewesen, zwischen {euro(low)} und {euro(high)} je Stück."
            )
    return lines


def markdown(run):
    lines = [f"# {run}", ""]
    lines.append(f"- Status: {run.get_status_display()}. {run.ending}")
    lines.append(f"- Gedächtnis: {run.get_memory_mode_display()}")
    lines.append(f"- Startzahl: {run.seed}, Takte: {run.takt}, Kosten: {run.cost:.4f} $")
    lines += ["", "## Agenten", ""]
    for agent in run.agents.all():
        model = f"{agent.get_provider_display()} {agent.model}".strip()
        lines.append(f"- **{agent.name}**, {agent.role}, {model}. {agent.character}")
    lines += ["", "## Aufgaben", ""]
    for task in run.tasks.select_related("assignee"):
        limit = f", Grenze {euro(task.limit)} je Stück" if task.limit is not None else ""
        lines.append(f"- {task} ({task.get_status_display()}{limit})")
        lines += [f"  - {r.author.name}: {r.text}" for r in task.results.select_related("author")]
    if run.metrics:
        lines += ["", "## Schlüsselfakten", ""]
        lines += [f"- {fact}" for fact in run.metrics.get("facts", [])]
    if run.summary:
        lines += ["", "## Auswertung", "", run.summary]
    lines += ["", "## Protokoll"]
    takt = None
    for event in run.events.select_related("agent"):
        if event.takt != takt:
            takt = event.takt
            lines += ["", f"### Takt {takt}", ""]
        who = f"**{event.agent.name}** " if event.agent else ""
        lines.append(f"- {who}[{event.get_kind_display()}] {event.text}")
    return "\n".join(lines) + "\n"
