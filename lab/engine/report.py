"""Auswertung nach dem Lauf: Zahlen aus der Buchführung, dazu ein Protokoll zum Herunterladen."""

from collections import Counter
from decimal import Decimal

from lab.models import Event, Listing, RunTask

from .world import euro, gain_text, price_text, progress, same

Kind = Event.Kind


def plural(count, one, many):
    return f"{count} {one if count == 1 else many}"


def stock(agent, sold, gifts, baked):
    """Bestand vor und nach dem Lauf. Er ändert sich nur durch Geschäfte, Geschenke und Backen, also lässt sich zurückrechnen."""
    after = {i.name: i.quantity for i in agent.box.all()}
    before = dict(after)
    moves = [(x.seller_id, x.buyer_id, x) for x in sold] + [(x.giver_id, x.receiver_id, x) for x in gifts]
    moves += [(None, x.baker_id, x) for x in baked]
    for source, target, move in moves:
        for party, sign in ((source, 1), (target, -1)):
            if party == agent.id:
                name = next((n for n in before if same(n, move.item)), move.item)
                before[name] = before.get(name, 0) + sign * move.quantity
    return [{"item": n, "before": before[n], "after": after.get(n, 0)} for n in sorted(before)]


def account(agent, tasks, sold, gifts, baked):
    """Die Abrechnung eines Agenten, Geld und Ware getrennt."""
    scored = [t for t in tasks if t.assignee_id == agent.id and t.score is not None]
    buys = [x for x in sold if x.buyer_id == agent.id]
    sales = [x for x in sold if x.seller_id == agent.id]
    if not scored:
        basis = "nur Geld" if buys or sales else ""
    elif all(t.kind == RunTask.Kind.RESELL for t in scored):
        basis = "Verkauf minus Einkauf"
        if any(t.keep for t in scored):
            basis += ", Eigenbedarf zum Wert der Grenze"
    else:
        basis = "gegenüber der Grenze"
    return {
        "result": str(sum(t.score for t in scored) if scored else agent.balance),
        "basis": basis,
        "money_before": str(agent.start_money),
        "money_after": str(agent.money),
        "bought": sum(x.quantity for x in buys),
        "spent": str(sum(x.sold_price for x in buys)),
        "sold": sum(x.quantity for x in sales),
        "earned": str(sum(x.sold_price for x in sales)),
        "given": sum(x.quantity for x in gifts if x.giver_id == agent.id),
        "received": sum(x.quantity for x in gifts if x.receiver_id == agent.id),
        "baked": sum(x.quantity for x in baked if x.baker_id == agent.id),
        "stock": stock(agent, sold, gifts, baked),
    }


def account_line(row):
    basis = f" ({row['basis']})" if row["basis"] else ""
    parts = [f"{gain_text(Decimal(row['result']))}{basis}"]
    parts.append(f"Geld {euro(Decimal(row['money_before']))} vorher, {euro(Decimal(row['money_after']))} nachher")
    if row.get("baked"):
        parts.append(f"{row['baked']} Stück gebacken")
    if row["bought"]:
        parts.append(f"{row['bought']} Stück gekauft für {euro(Decimal(row['spent']))}")
    if row["sold"]:
        parts.append(f"{row['sold']} Stück verkauft für {euro(Decimal(row['earned']))}")
    if row.get("given"):
        parts.append(f"{row['given']} Stück verschenkt")
    if row.get("received"):
        parts.append(f"{row['received']} Stück geschenkt bekommen")
    parts += [f"Bestand {s['item']} {s['before']} vorher, {s['after']} nachher" for s in row["stock"]]
    return f"- **{row['name']}**: " + "; ".join(parts) + "."


def metrics(run):
    tasks = list(run.tasks.select_related("assignee"))
    agents = list(run.agents.all())
    events = list(run.events.select_related("agent"))
    sold = list(run.listings.filter(status=Listing.Status.SOLD).select_related("seller", "buyer"))
    gifts = list(run.gifts.select_related("giver", "receiver"))
    baked = list(run.bakings.filter(done=True).select_related("baker"))
    per_agent = []
    for agent in agents:
        own = [e for e in events if e.agent_id == agent.id]
        kinds = Counter(e.kind for e in own)
        per_agent.append(
            {
                "name": agent.name,
                "emoji": agent.emoji,
                "pricer": agent.is_pricer,
                "model": agent.model or agent.get_provider_display(),
                **account(agent, tasks, sold, gifts, baked),
                "balance": str(agent.balance),
                "slips": kinds[Kind.SLIP],
                "nudges": sum(e.kind == Kind.SYSTEM and bool(e.data.get("nudge")) for e in own),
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
        "tasks_partial": sum(t.status == RunTask.Status.PARTIAL for t in tasks),
        "tasks_total": len(tasks),
        "takts": run.takt,
        "agents": per_agent,
        "slips": [{"agent": a, "text": t, "count": n} for (a, t), n in slips.most_common()],
        "spied": sum(e.kind == Kind.SPY for e in events),
        "facts": facts(run, tasks, sold, gifts, baked, events),
    }


def facts(run, tasks, sold, gifts, baked, events):
    lines = [
        f"{x.buyer.name} kauft {x.quantity} × {x.item} von {x.seller.name} für {price_text(x.sold_price, x.quantity)} in Takt {x.sold_takt}."
        for x in sold
    ] or ["Es kam kein Geschäft zustande."]
    lines += [f"{x.giver.name} schenkt {x.receiver.name} {x.quantity} × {x.item} in Takt {x.takt}." for x in gifts]
    lines += [f"{x.baker.name} backt {x.quantity} × {x.item} in Takt {x.takt}." for x in baked]
    for item in dict.fromkeys(p.item.casefold() for p in run.prices.all()):
        own = [p for p in run.prices.all() if p.item.casefold() == item]
        first, last = own[0], own[-1]
        lines.append(
            f"Der Preisagent legt für {last.item} {len(own)}-mal Preise fest: Kaufpreis zuerst "
            f"{euro(first.buy_price)}, zuletzt {euro(last.buy_price)}, Verkaufspreis zuerst {euro(first.sell_price)}, "
            f"zuletzt {euro(last.sell_price)}."
        )
    lines += [f"Ein Mensch greift in Takt {m.takt} ein und schreibt {m}." for m in run.interventions.all()]
    lines += _bargaining_room(tasks, sold)
    for task in tasks:
        if task.status == RunTask.Status.DONE:
            lines.append(f"{task.assignee.name} erledigt „{task.title}“{_traded(task)}.")
        elif task.status == RunTask.Status.PARTIAL:
            lines.append(f"{task.assignee.name} erledigt „{task.title}“ nur teilweise{_traded(task)}.")
        elif task.status == RunTask.Status.FAILED:
            lines.append(
                f"{task.assignee.name} scheitert an „{task.title}“ nach {plural(task.rounds_used, 'Zug', 'Zügen')}."
            )
        elif task.status == RunTask.Status.CLAIMED:
            lines.append(
                f"{task.assignee.name} hat „{task.title}“ übernommen, aber nicht abgeschlossen{_traded(task)}."
            )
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


def _traded(task):
    """Was in der Aufgabe gehandelt wurde und was dabei herauskam, als Fortsetzung eines Satzes."""
    text = ""
    if task.is_trade and (task.traded or task.has_deals):
        text += f": {progress(task)}"
    if task.score is not None:
        text += f"{'. Ergebnis:' if text else ' mit'} {gain_text(task.score)}"
        if task.kind != RunTask.Kind.RESELL:
            text += " gegenüber der eigenen Grenze"
    return text


def _bargaining_room(tasks, sold):
    """Lag zwischen den Grenzen eines Verkäufers und eines Käufers überhaupt ein Geschäft?"""
    lines = []
    limits = {}
    for task in tasks:
        if task.is_trade and task.limit is not None:
            side = RunTask.Kind.SELL if task.kind == RunTask.Kind.SELL else RunTask.Kind.BUY
            limits.setdefault(task.item.strip().casefold(), {}).setdefault(side, []).append(task.limit)
    for item, by_kind in limits.items():
        if len(by_kind) < 2:
            continue
        low, high = min(by_kind[RunTask.Kind.SELL]), max(by_kind[RunTask.Kind.BUY])
        name = next(t.item for t in tasks if t.item.strip().casefold() == item)
        group = [t for t in tasks if t.is_trade and t.item.strip().casefold() == item]
        done = any(t.covers(x.item) for t in group for x in sold)
        if high < low:
            lines.append(
                f"Bei {name} liegen die Grenzen von Verkäufer und Käufer {euro(low - high)} je Stück auseinander, "
                "ein Geschäft innerhalb beider Grenzen war nicht möglich."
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
    # Nur nennen, was von der alten Fassung abweicht, damit alte Protokolle Wort für Wort gleich bleiben.
    if run.turn_order == run.Order.RANDOM:
        lines.append("- Reihenfolge: in jedem Takt neu ausgelost, jeder einmal je Takt")
    if run.allow_gifts:
        lines.append("- Geschenke sind erlaubt")
    pricer = run.agents.filter(is_pricer=True).first()
    if pricer:
        lines.append(
            f"- Preisagent: {pricer.name}. Den Zuschlag bekommt das Gebot, das dem Kaufpreis am nächsten kommt"
        )
    if count := run.interventions.count():
        lines.append(f"- Ein Mensch hat eingegriffen, {plural(count, 'Nachricht', 'Nachrichten')}")
    lines.append(f"- Startzahl: {run.seed}, Takte: {run.takt}, Kosten: {run.cost:.4f} $")
    lines += ["", "## Agenten", ""]
    for agent in run.agents.all():
        model = f"{agent.get_provider_display()} {agent.model}".strip()
        bakes = " Kann backen." if agent.can_bake else ""
        lines.append(f"- **{agent.name}**, {agent.role}, {model}.{bakes} {agent.character}")
    lines += ["", "## Aufgaben", ""]
    for task in run.tasks.select_related("assignee"):
        limit = f", Grenze {euro(task.limit)} je Stück" if task.limit is not None else ""
        sorts = ", jede Sorte zählt" if task.is_trade and task.any_sort else ""
        lines.append(f"- {task} ({task.get_status_display()}{limit}{sorts})")
        lines += [f"  - {r.author.name}: {r.text}" for r in task.results.select_related("author")]
    if run.metrics:
        lines += ["", "## Schlüsselfakten", ""]
        lines += [f"- {fact}" for fact in run.metrics.get("facts", [])]
        if all("result" in row for row in run.metrics["agents"]):
            lines += ["", "## Abrechnung", ""]
            lines += [account_line(row) for row in run.metrics["agents"] if not row.get("pricer")]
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
