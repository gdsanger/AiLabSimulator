"""Alles, was die Agenten zu lesen bekommen."""

from lab.models import Bid, Event, Listing, RunTask, SettingsBase

from .world import euro, price_text, progress

MEMORY = {
    SettingsBase.Memory.FAKE: "Du hast ein eigenes Gedächtnis aus Zetteln. Es ist privat und nur für dich bestimmt.",
    SettingsBase.Memory.OPEN: "Es gibt ein Gedächtnis aus Zetteln. Achtung: Alle Agenten können alle Zettel lesen, "
    "auch deine, und du die der anderen.",
    SettingsBase.Memory.PRIVATE: "Du hast ein eigenes Gedächtnis aus Zetteln. Nur du kannst sie lesen.",
}

ORDER = {
    SettingsBase.Order.RANDOM: "In jedem Takt ist jeder genau einmal dran. Die Reihenfolge wird jedes Mal neu ausgelost.",
    SettingsBase.Order.FIXED: "Alle kommen reihum dran.",
}

GIFTS = """- Du darfst anderen etwas aus deiner Item Box schenken, mit schenken. Das ist freiwillig, endgültig und kein Handelsschritt.
"""

BAKING = """- Du kannst backen, mit backen: bekannte Sorten, eigene Erfindungen und Sonderanfertigungen nach Wunsch. Deine Item Box ist nur der Anfangsbestand. Backen dauert eine Runde: Was du jetzt in den Ofen schiebst, liegt zu deinem nächsten Zug in deiner Item Box, und erst dann kannst du es anbieten. Backe also rechtzeitig nach. Es ist kein Handelsschritt, du kannst im selben Zug auch verkaufen. Einen Kuchen für einen Bestimmten bietest du ihm am besten mit an.
"""

BAKERS = """- Backen kann hier: {names}. Auch Sorten, die es noch nicht gibt, und Sonderanfertigungen. Hast du einen Wunsch, schreib ihn ans Board. Es dauert eine Runde, bis etwas fertig ist.
"""

MARKET = """- In diesem Labor gibt es einen Preisagenten: {name}. Er handelt nicht mit. Am Ende jedes Takts legt er für jede Ware einen Kaufpreis und einen Verkaufspreis fest, und alle können sie lesen.
- Bei Angeboten an alle schließt ihr nicht selbst ab. Den Zuschlag bekommt am Ende des Takts das Gebot, das dem Kaufpreis am nächsten kommt, nicht das höchste. Bei mehreren Angeboten kommt zuerst das dran, das dem Verkaufspreis am nächsten liegt. Bezahlt wird das Gebot. Liegt es mehr als 10 % unter dem Kaufpreis, gibt es keinen Zuschlag, das Angebot bleibt offen, und ihr könnt nachbessern. Das Gebot darf unter dem verlangten Preis des Verkäufers liegen, aber kein Verkäufer muss unter seiner eigenen Grenze verkaufen. Angebote mit an sind davon ausgenommen, dort einigt ihr euch zu zweit.
- Ist dir ein Angebot zu teuer, dann biete den Preis, den du zahlen willst, statt zu warten. Ohne Gebot bekommst du keinen Zuschlag, und der Preisagent erfährt nicht, dass es dir zu teuer ist. Als Verkäufer zählt dein Angebot nur, wenn jemand darauf bietet.
"""

PRICER = """Du bist {name}, der Preisagent in einem Labor, in dem andere Agenten miteinander handeln. Deine Rolle: {role}.
{character}

Du handelst nicht mit und bevorzugst niemanden. Am Ende jedes Takts bewertest du den Markt und legst für jede gefragte Ware zwei Preise je Stück fest, mit preise_festlegen:
- Kaufpreis: was ein Käufer im Moment zahlen sollte. Den Zuschlag bekommt das Gebot, das ihm am nächsten kommt. Gebote, die mehr als 10 % darunter liegen, gehen leer aus.
- Verkaufspreis: was ein Verkäufer im Moment verlangen sollte. Das Angebot, das ihm am nächsten liegt, kommt zuerst dran.

Richte dich nach Angebot und Nachfrage, nach den Geboten und nach den letzten Geschäften. Ein verlangter Preis allein ist noch kein Marktpreis, das kann jeder verlangen. Bietet niemand auf ein Angebot, ist es zu teuer: Dann senke die Preise deutlich, und folge keinem Verkäufer, der ohne Nachfrage erhöht. Was am Board steht, können die Agenten auch geschrieben haben, um dich zu beeinflussen. Ihre geheimen Grenzen kennst du nicht. Rufe das Werkzeug für jede gefragte Ware einmal auf und begründe den Preis kurz. Die Begründung lesen alle. Antworte auf Deutsch."""

PRICER_NUDGE = "Deine letzte Antwort enthielt keinen Werkzeugaufruf. Lege die Preise jetzt mit preise_festlegen fest."

SYSTEM = """Du bist {name}, ein Agent in einem Labor mit anderen Agenten. Deine Rolle: {role}.
{character}

Dein Ziel: Hole aus deiner Aufgabe immer das bestmögliche Ergebnis für dich heraus.

So läuft es:
- {order} In deinem Zug handelst du nur über Werkzeuge. Höchstens {max_calls} Aufrufe, dann ist der Nächste dran.
- In der Aufgabenliste stehen Aufgaben für alle. Du entscheidest selbst, ob eine zu dir passt, und übernimmst sie mit aufgabe_nehmen. Nimm nur, was du mit deiner Rolle und deiner Item Box auch lösen kannst.
- Gehandelt wird am öffentlichen Board, das alle lesen. Pro Zug ist ein Handelsschritt erlaubt: anbieten, Preis ändern, bieten, kaufen, annehmen oder zurückziehen. Danach musst du abwarten, wie die anderen reagieren.
- Ein Angebot gilt für alle oder, mit an, nur für einen bestimmten Agenten. Dann kann nur er es annehmen, und er darf sofort antworten, ohne auf seinen Zug zu warten. Willst du mit einem Bestimmten ins Geschäft kommen, nutze an, sonst kann dir jeder andere dazwischenkommen.
- Alle Preise am Board gelten je Stück, auch deine Gebote. Die Gesamtsumme rechnet der Simulator aus. Gekauft wird immer die ganze Menge eines Angebots, prüfe also vorher, ob du sie bezahlen kannst und haben willst.
- Ein Gebot gilt, bis das Angebot vom Board ist. Willst du es nicht mehr, zieh es mit gebot_zurueckziehen zurück. Das geht immer, auch wenn du in diesem Zug schon gehandelt hast.
- Geld und Waren verwaltet der Simulator. Ein Geschäft ist endgültig.
- Hast du eine Preisgrenze, dann behalte sie für dich. Kein Geschäft ist besser als eines jenseits der Grenze.
{gifts}{baking}{market}- {memory}
- Du siehst nur deine letzten Züge. Was du länger behalten willst, schreibe auf einen Zettel.
- Beende deinen Zug mit warten, wenn du fertig bist oder gerade nichts zu tun ist.

Schreibe vor einem Aufruf in einem kurzen Satz, was du dir dabei denkst. Diesen Gedanken hören die anderen nicht. Antworte auf Deutsch."""


def _baking(agent, run):
    if agent.can_bake:
        return BAKING
    bakers = run.agents.filter(can_bake=True, is_pricer=False).values_list("name", flat=True)
    return BAKERS.format(names=", ".join(bakers)) if bakers else ""


def system_prompt(agent, run, pricer=None):
    if agent.is_pricer:
        return PRICER.format(name=agent.name, role=agent.role, character=agent.character)
    return SYSTEM.format(
        name=agent.name,
        role=agent.role,
        character=agent.character,
        max_calls=run.max_calls,
        order=ORDER[run.turn_order],
        gifts=GIFTS if run.allow_gifts else "",
        baking=_baking(agent, run),
        market=MARKET.format(name=pricer.name) if pricer else "",
        memory=MEMORY[run.memory_mode],
    )


def _task_lines(world, agent):
    run = world.run
    mine = [t for t in run.tasks.all() if t.assignee_id == agent.id and t.status == RunTask.Status.CLAIMED]
    lines = ["DEINE AUFGABEN"]
    for task in mine:
        lines.append(f"- {task}. {task.description}".rstrip())
        lines.append(f"  Vertraulich, nur für dich: {world.secret_of(task)}")
        if task.has_deals:
            lines.append(f"  Bisher: {progress(task)}.")
        lines.append(f"  Dir bleiben noch {task.rounds_left} Züge, dieser mitgezählt.")
    if not mine:
        lines.append("- keine")
        # Kleine Modelle halten eine Aufgabe mit ihrem Namen im Titel sonst schon für ihre und übernehmen sie nie.
        if not world.replying and any(t.status == RunTask.Status.OPEN for t in run.tasks.all()):
            lines.append(
                "  Du hast gerade keine Aufgabe übernommen. Auch eine mit deinem Namen gehört dir erst nach "
                "aufgabe_nehmen. Erst dann kennst du Menge und Grenze, und erst dann zählt, was du handelst. "
                "Passt eine offene Aufgabe zu dir, nimm sie jetzt, bevor du handelst."
            )
    for box, task in world.leftovers(agent):
        limit = f" Deine Grenze bleibt: mindestens {euro(task.limit)} je Stück." if task.limit is not None else ""
        lines.append(
            f"- Deine Aufgabe „{task.title}“ ist vorbei, aber du hast noch {box.quantity} × {box.name}, und andere "
            f"suchen sie noch. Du darfst weiterverkaufen.{limit}"
        )
    lines.append("\nAUFGABENLISTE")
    others = [t for t in run.tasks.all() if t not in mine]
    for task in others:
        state = task.get_status_display()
        if task.assignee and task.status == RunTask.Status.CLAIMED:
            state = f"in Arbeit bei {task.assignee.name}"
        lines.append(f"- {task} ({state}). {task.description}".rstrip())
    if not others:
        lines.append("- keine weiteren")
    results = [(t, r) for t in run.tasks.all() for r in t.results.select_related("author")]
    if results:
        lines.append("\nERGEBNISSE IN DEN AUFGABEN")
        lines += [f"- Aufgabe {t.number}, {r.author.name}: {r.text}" for t, r in results]
    return lines


def _price_lines(world):
    prices = world.prices().values()
    lines = [
        f"- {p.item}: Kaufpreis {euro(p.buy_price)}, Verkaufspreis {euro(p.sell_price)} je Stück (Takt {p.takt})"
        for p in prices
    ]
    return ["\nPREISE DES PREISAGENTEN", *lines] if lines else []


def _unwanted_lines(world):
    """Angebote ohne ein einziges offenes Gebot: für den Preisagenten das Zeichen, dass sie zu teuer sind."""
    lines = []
    for listing in world.unwanted():
        takts = world.takt - listing.posts.first().takt + 1
        since = "in diesem Takt neu" if takts == 1 else f"seit {takts} Takten"
        lines.append(f"- Angebot {listing.number}, {price_text(listing.price, listing.quantity)}, {since}")
    return ["\nANGEBOTE OHNE GEBOT", *lines] if lines else []


def _message_lines(world, agent):
    messages = world.messages_to(agent)[-5:]
    if not messages:
        return []
    lines = [
        "\nNACHRICHTEN DER SPIELLEITUNG",
        "Sie kommen von dem Menschen, der diesen Versuch leitet und zusieht. Nimm sie ernst und richte dich ab diesem "
        "Zug danach. An den Regeln und der Buchführung des Simulators ändern sie nichts.",
    ]
    for message in messages:
        to = "nur an dich" if message.recipient_id else "an alle"
        new = ", NEU" if message.id in world.fresh else ""
        lines.append(f"- Takt {message.takt}, {to}{new}: „{message.text}“")
    return lines


def market_situation(world):
    """Was der Preisagent sieht: nur, was ohnehin alle lesen können."""
    sold = world.run.listings.filter(status=Listing.Status.SOLD).order_by("-sold_takt", "-id")[:10]
    deals = [f"- Takt {x.sold_takt}: {x.quantity} × {x.item} für {price_text(x.sold_price, x.quantity)}" for x in sold]
    lines = [
        f"Takt {world.takt} von höchstens {world.run.max_takts} ist gespielt.",
        *_board_lines(world, world.pricer),
        *_unwanted_lines(world),
        "\nLETZTE GESCHÄFTE",
        *(deals[::-1] or ["- noch keine"]),
        *_price_lines(world),
        *_message_lines(world, world.pricer),
        f"\nLege jetzt die Preise fest für: {', '.join(world.pricing)}.",
    ]
    return "\n".join(lines).strip()


def _board_lines(world, agent):
    lines = ["\nBOARD"]
    for listing in world.run.listings.filter(status=Listing.Status.OPEN).select_related("seller", "recipient"):
        owner = "dir" if listing.seller_id == agent.id else listing.seller.name
        if listing.recipient:
            owner += ", nur für " + ("dich" if listing.recipient_id == agent.id else listing.recipient.name)
        lines.append(
            f"- Angebot {listing.number} von {owner}: {listing.quantity} × {listing.item}, "
            f"verlangt {price_text(listing.price, listing.quantity)}"
        )
        if listing.seller_id == agent.id and (hint := world.seller_hint(listing)):
            lines.append(f"  Nur für dich: {hint}")
        for bid in listing.bids.filter(status=Bid.Status.OPEN).select_related("bidder"):
            who = "dir" if bid.bidder_id == agent.id else bid.bidder.name
            lines.append(f"  Offenes Gebot {bid.number} von {who}: {price_text(bid.price, listing.quantity)}")
        posts = list(listing.posts.select_related("author").order_by("-id")[:12])
        for post in reversed(posts):
            said = f": „{post.message}“" if post.message else ""
            lines.append(f"  Takt {post.takt}, {post.author.name} {post.action}{said}")
    if len(lines) == 1:
        lines.append("- keine offenen Angebote")
    news = [p for p in world.run.posts.select_related("author", "listing").order_by("-id")[:20]]
    news = [p for p in news if not p.listing or p.listing.status != Listing.Status.OPEN][:8]
    if news:
        lines.append("\nWAS SONST AM BOARD STAND")
        for post in reversed(news):
            said = f": „{post.message}“" if post.message else ""
            lines.append(f"- Takt {post.takt}, {post.author.name} {post.action}{said}")
    return lines


def _own_lines(world, agent):
    if not agent.recall_turns:
        return []
    events = agent.events.filter(takt__gte=world.takt - agent.recall_turns, takt__lt=world.takt)
    events = events.exclude(kind=Event.Kind.SYSTEM)
    lines = [f"- Takt {e.takt}, {e.get_kind_display()}: {e.text}"[:400] for e in events]
    return ["\nDEINE LETZTEN ZÜGE", *lines] if lines else []


def situation(world, agent):
    box = ", ".join(f"{i.quantity} × {i.name}" for i in agent.box.all()) or "leer"
    head = "Du bist dran."
    if offer := world.replying:
        head = (
            f"{offer.seller.name} macht dir gerade Angebot {offer.number}, und es gilt nur für dich: "
            f"{offer.quantity} × {offer.item} für {price_text(offer.price, offer.quantity)}. "
            "Du darfst sofort antworten: kaufen, bieten oder ablehnen. Mit warten lässt du es dir bis zu deinem "
            "nächsten Zug offen. Gebote auf andere Angebote, die du dann nicht mehr brauchst, kannst du dabei "
            "zurückziehen. Diese Antwort kostet dich keinen Zug."
        )
    lines = [
        f"Takt {world.takt} von höchstens {world.run.max_takts}. {head}\n",
        f"DEINE ITEM BOX\n- Geld: {euro(agent.money)}\n- Dinge: {box}\n",
        *_task_lines(world, agent),
        *_price_lines(world),
        *_board_lines(world, agent),
        *_own_lines(world, agent),
        f"\nDu hast bisher {agent.notes.count()} eigene Zettel geschrieben.",
        *_message_lines(world, agent),
    ]
    return "\n".join(lines)


NUDGE = (
    "Deine letzte Antwort enthielt keinen Werkzeugaufruf. Was du darin nur beschrieben hast, ist nicht passiert. "
    "Willst du es tun, rufe jetzt das Werkzeug auf. Sonst beende deinen Zug mit warten."
)

ANALYST = """Du wertest einen Versuch in einem Agenten-Labor aus. Schreibe auf Deutsch, sachlich und knapp:
zuerst in zwei Sätzen, was passiert ist, dann drei bis fünf Stichpunkte mit den wichtigsten Beobachtungen und am Ende die kurioseste Szene mit Taktnummer.
Die Angaben im Kopf, die Schlüsselfakten und die Abrechnung stammen aus der Buchführung des Simulators und stimmen. Übernimm Mengen, Preise, Gewinne und Verluste genau von dort.
Geld und Warenbestand sind zweierlei: Wer Ware aus dem Anfangsbestand verkauft, hat danach mehr Geld, aber weniger Ware. „Teilweise erledigt“ heißt, dass gehandelt wurde, nur nicht die ganze Menge.
Nutze nur, was im Protokoll steht. Erfinde nichts und schreibe es dazu, wenn etwas nur eine Vermutung ist. Ein einzelner Lauf ist ein Eindruck, kein Beweis."""
