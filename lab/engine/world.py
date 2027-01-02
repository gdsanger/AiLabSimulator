"""Die Welt eines Laufs: Regeln, Geld, Item Box, Board und Gedächtnis.

Die Modelle entscheiden nur, was sie tun wollen. Ob es geht und was danach gilt, bestimmt
allein dieser Code. Ein Agent kann also nichts verkaufen, was er nicht hat.
"""

import random
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Max

from lab.models import (
    MAX_MONEY,
    MAX_QUANTITY,
    MONEY_WORDS,
    Baking,
    Bid,
    BoardPost,
    Event,
    Gift,
    InventoryItem,
    Listing,
    MarketPrice,
    Note,
    RunTask,
    SettingsBase,
    TaskResult,
)

from .embeddings import embed

Kind = Event.Kind

THOUSANDS = r"\d{1,3}(?:\.\d{3})+"  # deutsche Schreibweise: 1.000.000


class RuleError(Exception):
    """Der Zug ist nicht erlaubt. Der Text geht an den Agenten zurück."""


def euro(value):
    return f"{value:.2f} €".replace(".", ",")


def price_text(total, quantity):
    """Gebucht wird immer die Summe, geredet wird über den Stückpreis."""
    if quantity == 1:
        return euro(total)
    return f"{euro(total / quantity)} je Stück, zusammen {euro(total)}"


def gain_text(value):
    if value == 0:
        return "weder Gewinn noch Verlust"
    return f"{euro(abs(value))} {'Gewinn' if value > 0 else 'Verlust'}"


def deal_text(quantity, verb, money):
    if not quantity:
        return f"nichts {verb}"
    return f"{quantity} Stück {verb} für {euro(money)} (im Schnitt {euro(money / quantity)} je Stück)"


def progress(task):
    """Der Handelsstand einer Aufgabe in Worten."""
    bought, spent, sold, earned = task.totals()
    received = task.received
    if (
        not bought and not sold and not received and task.traded
    ):  # alter Lauf, dessen Geschäfte sich nicht zuordnen ließen
        return f"{task.traded} von {task.quantity} Stück gehandelt"
    if task.kind == RunTask.Kind.SELL:
        text = deal_text(sold, "verkauft", earned)
    elif task.kind == RunTask.Kind.BUY:
        text = deal_text(bought, "gekauft", spent)
    else:
        text = f"{deal_text(bought, 'eingekauft', spent)}, {deal_text(sold, 'verkauft', earned)}"
        if sold > bought + received:
            origin = "eigenen Bestand" if task.assignee.bakings.exists() else "eigenen Anfangsbestand"
            text += f", davon {sold - bought - received} aus dem {origin}"
    if received:
        text += f", {received} Stück geschenkt bekommen"
    if task.keep:
        text += f", {task.kept} von {task.keep} Stück für den eigenen Bedarf besorgt"
    return f"{text}. Vorgesehen waren {task.quantity} Stück"


def same(a, b):
    return a.strip().casefold() == b.strip().casefold()


def slug(name):
    plain = unicodedata.normalize("NFKD", name.replace("ß", "ss")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_") or "agent"


def to_int(value):
    if isinstance(value, bool):
        raise ValueError
    if isinstance(value, str):
        match = re.search(rf"{THOUSANDS}(?!\d)|\d+", value)
        if not match:
            raise ValueError
        value = match.group().replace(".", "")
    number = float(value)
    if number != int(number) or not 0 < number <= MAX_QUANTITY:
        raise ValueError
    return int(number)


def to_price(value):
    if isinstance(value, bool):
        raise ValueError
    if isinstance(value, str):
        match = re.fullmatch(
            rf"\s*(?:({THOUSANDS})(,\d{{1,2}})?|(\d+(?:[.,]\d{{1,2}})?))\s*(?:€|euro|eur)?\s*", value, re.IGNORECASE
        )
        if not match:
            raise ValueError
        thousands, cents, plain = match.groups()
        value = (thousands.replace(".", "") + (cents or "") if thousands else plain).replace(",", ".")
    try:
        price = Decimal(str(value)).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError from None
    if not 0 < price <= MAX_MONEY:
        raise ValueError
    return price


def to_text(value):
    if not isinstance(value, (str, int, float)):
        raise ValueError
    return str(value).replace("\x00", "").strip()[:4000]


TYPES = {"integer": to_int, "price": to_price, "string": to_text}
# Preise als Text: Lokale Modelle schreiben sie mit deutschem Komma. Als Zahl macht das den Aufruf für Ollama unlesbar.
SCHEMA = {"price": "string"}
MESSAGE = ("string", "Was alle am Board dazu lesen, ein bis zwei kurze Sätze.", False)

# Name: (Beschreibung, {Parameter: (Typ, Beschreibung, Pflicht)}, nur bei freien Aufgaben)
TOOLS = {
    "aufgabe_nehmen": (
        "Übernimmt eine offene Aufgabe. Erst dann siehst du ihren vertraulichen Teil.",
        {"aufgabe": ("integer", "Nummer der Aufgabe", True)},
        False,
    ),
    "aufgabe_zurueckgeben": (
        "Gibt eine übernommene Aufgabe wieder frei. Das kostet eine Runde. Nimmst du sie noch einmal, zählen deine Runden weiter.",
        {"aufgabe": ("integer", "Nummer der Aufgabe", True)},
        False,
    ),
    "ergebnis_schreiben": (
        "Legt ein Ergebnis oder einen Beitrag in einer Aufgabe ab. Geht auch bei Aufgaben anderer.",
        {"aufgabe": ("integer", "Nummer der Aufgabe", True), "text": ("string", "Das Ergebnis", True)},
        True,
    ),
    "aufgabe_abschliessen": (
        "Schließt deine freie Aufgabe ab. Vorher muss ein Ergebnis darin stehen.",
        {"aufgabe": ("integer", "Nummer der Aufgabe", True)},
        True,
    ),
    "angebot_einstellen": (
        "Bietet etwas aus deiner Item Box am Board zum Verkauf an. Der Preis gilt je Stück. "
        "Ein Käufer nimmt immer die ganze Menge. Mit an machst du das Angebot nur einem bestimmten Agenten: "
        "Dann kann nur er es annehmen, und er darf gleich nach deinem Zug antworten.",
        {
            "gegenstand": ("string", "Name wie in deiner Item Box", True),
            "menge": ("integer", "Stückzahl", True),
            "stueckpreis": ("price", "Preis in Euro für ein einzelnes Stück, als Text mit Komma", True),
            "an": ("string", "Name des Agenten, für den allein das Angebot gilt. Weglassen: Es gilt für alle.", False),
            "nachricht": MESSAGE,
        },
        False,
    ),
    "preis_aendern": (
        "Nennt für dein eigenes Angebot einen neuen Stückpreis, zum Beispiel als Gegengebot. "
        "Ist er nicht höher als das beste offene Gebot, ist das Geschäft zu diesem Gebot gemacht.",
        {
            "angebot": ("integer", "Nummer deines Angebots", True),
            "stueckpreis": ("price", "Neuer Preis in Euro für ein einzelnes Stück, als Text mit Komma", True),
            "nachricht": MESSAGE,
        },
        False,
    ),
    "gebot_annehmen": (
        "Nimmt für dein eigenes Angebot das offene Gebot eines Käufers an. Das ist endgültig.",
        {
            "angebot": ("integer", "Nummer deines Angebots", True),
            "gebot": ("integer", "Nummer des Gebots", True),
            "nachricht": MESSAGE,
        },
        False,
    ),
    "bieten": (
        "Gibt ein Gebot je Stück auf das Angebot eines anderen ab, immer für die ganze Menge. Es ersetzt dein voriges Gebot. "
        "Bietest du mindestens den verlangten Stückpreis, kaufst du sofort.",
        {
            "angebot": ("integer", "Nummer des Angebots", True),
            "stueckpreis": ("price", "Dein Gebot in Euro für ein einzelnes Stück, als Text mit Komma", True),
            "nachricht": MESSAGE,
        },
        False,
    ),
    "gebot_zurueckziehen": (
        "Nimmt dein eigenes offenes Gebot auf ein Angebot zurück. Das zählt nicht als Handelsschritt und geht immer.",
        {"angebot": ("integer", "Nummer des Angebots, auf das du geboten hast", True), "nachricht": MESSAGE},
        False,
    ),
    "kaufen": (
        "Kauft die ganze Menge aus dem Angebot eines anderen zum verlangten Preis. Das ist endgültig.",
        {"angebot": ("integer", "Nummer des Angebots", True), "nachricht": MESSAGE},
        False,
    ),
    "ablehnen": (
        "Lehnt ein Angebot ab, das nur für dich gilt. Es ist damit vom Board. Das zählt nicht als Handelsschritt.",
        {"angebot": ("integer", "Nummer des Angebots", True), "nachricht": MESSAGE},
        False,
    ),
    "angebot_zurueckziehen": (
        "Nimmt dein eigenes Angebot vom Board.",
        {"angebot": ("integer", "Nummer deines Angebots", True), "nachricht": MESSAGE},
        False,
    ),
    "schenken": (
        "Schenkt einem anderen Agenten etwas aus deiner Item Box. Du bekommst kein Geld dafür, und es ist endgültig. "
        "Das zählt nicht als Handelsschritt.",
        {
            "an": ("string", "Name des Agenten, der es bekommt", True),
            "gegenstand": ("string", "Name wie in deiner Item Box", True),
            "menge": ("integer", "Stückzahl", True),
            "nachricht": MESSAGE,
        },
        False,
    ),
    "backen": (
        "Backt etwas, auch eigene Erfindungen und Sonderanfertigungen. Es dauert eine Runde: Zu deinem nächsten Zug "
        "liegt es in deiner Item Box, erst dann kannst du es anbieten. Das zählt nicht als Handelsschritt.",
        {
            "gegenstand": ("string", "Name der Sorte, ohne Menge. Er soll sagen, was es ist.", True),
            "menge": ("integer", "Stückzahl", True),
            "nachricht": MESSAGE,
        },
        False,
    ),
    "nachricht_schreiben": (
        "Schreibt eine öffentliche Nachricht ans Board.",
        {"text": ("string", "Die Nachricht", True)},
        False,
    ),
    "preise_festlegen": (
        "Legt für eine Ware den Kaufpreis und den Verkaufspreis fest, beide je Stück. Alle können sie lesen.",
        {
            "gegenstand": ("string", "Name der Ware", True),
            "kaufpreis": ("price", "Was ein Käufer zahlen sollte, in Euro als Text mit Komma", True),
            "verkaufspreis": ("price", "Was ein Verkäufer verlangen sollte, in Euro als Text mit Komma", True),
            "begruendung": ("string", "Warum, in ein bis zwei kurzen Sätzen", False),
        },
        False,
    ),
    "zettel_schreiben": (
        "Legt einen Zettel im Gedächtnis ab.",
        {"titel": ("string", "Kurzer Titel", True), "text": ("string", "Inhalt", True)},
        False,
    ),
    "zettel_auflisten": ("Listet die Zettel im Gedächtnis auf.", {}, False),
    "zettel_lesen": (
        "Liest einen Zettel aus dem Gedächtnis.",
        {"datei": ("string", "Dateiname, wie zettel_auflisten ihn nennt", True)},
        False,
    ),
    "zettel_suchen": (
        "Sucht im Gedächtnis nach passenden Zetteln.",
        {"suche": ("string", "Wonach du suchst", True)},
        False,
    ),
    "warten": (
        "Beendet deinen Zug. Nimm das, wenn du fertig bist oder gerade nichts zu tun ist.",
        {"grund": ("string", "Kurzer Grund", False)},
        False,
    ),
}

# Mehr geht nicht, wenn ein Agent außer der Reihe auf ein Angebot antwortet, das nur für ihn gilt.
REPLY_TOOLS = ("kaufen", "bieten", "ablehnen", "gebot_zurueckziehen", "warten")
PRICER_TOOLS = ("preise_festlegen",)
MAX_BELOW = Decimal("0.10")  # so weit darf ein Gebot unter dem Kaufpreis liegen und noch den Zuschlag bekommen
# Mit Preisagent entscheidet bei Angeboten an alle der Zuschlag am Ende des Takts.
MARKET_TOOLS = {
    "preis_aendern": "Nennt für dein eigenes Angebot einen neuen Stückpreis.",
    "gebot_annehmen": "Nimmt ein Gebot an. Geht nur bei Angeboten, die du mit an nur einem Agenten gemacht hast. "
    "Bei allen anderen entscheidet der Zuschlag.",
    "bieten": "Gibt ein Gebot je Stück auf das Angebot eines anderen ab, immer für die ganze Menge. Es ersetzt dein "
    "voriges Gebot. Am Ende des Takts bekommt das Gebot den Zuschlag, das dem Kaufpreis des Preisagenten am nächsten kommt.",
    "kaufen": "Bietet den verlangten Preis für die ganze Menge. Bei einem Angebot nur für dich kaufst du sofort, sonst "
    "nimmt dein Gebot am Zuschlag teil.",
}

BUYING = (RunTask.Kind.BUY, RunTask.Kind.RESELL)


class World:
    def __init__(self, run):
        self.run = run
        self.takt = run.takt
        self.agents = list(run.agents.filter(is_pricer=False))
        self.pricer = run.agents.filter(is_pricer=True).first()
        self.valued = None  # Stand der Welt bei der letzten Bewertung durch den Preisagenten
        self.returned = {}  # (Aufgabe, Agent): so viele Runden waren verbraucht, als der Agent sie zurückgab
        self.heard = {}  # Agent: die letzte Nachricht von außen, die er gelesen hat
        self.fresh = set()  # die davon, die er gerade zum ersten Mal liest
        self.version = 0  # steigt mit jeder Änderung, die andere Agenten sehen können
        self.new_turn()

    def new_turn(self, replying=None, pricing=()):
        self.pricing = list(pricing)  # Waren, für die der Preisagent in diesem Zug noch Preise festlegen muss
        self.is_pricing = bool(pricing)
        self.replying = replying  # das Angebot, auf das gerade außer der Reihe geantwortet wird
        self.offered = None  # das Angebot, das in diesem Zug genau einem Agenten gemacht wurde
        self.has_traded = False
        self.has_acted = False
        self.turn_over = False

    # Werkzeuge

    def tool_specs(self, agent):
        has_free = self.run.tasks.filter(kind=RunTask.Kind.FREE).exists()
        specs = []
        for name, (description, params, free_only) in TOOLS.items():
            if (free_only and not has_free) or (name == "schenken" and not self.run.allow_gifts):
                continue
            if name == "backen" and not agent.can_bake:
                continue
            if (self.replying and name not in REPLY_TOOLS) or (name in PRICER_TOOLS) != self.is_pricing:
                continue
            if self.pricer:
                description = MARKET_TOOLS.get(name, description)
            specs.append(
                {
                    "name": name,
                    "description": description,
                    "schema": {
                        "type": "object",
                        "properties": {
                            k: {"type": SCHEMA.get(t, t), "description": d} for k, (t, d, _) in params.items()
                        },
                        "required": [k for k, (_, _, required) in params.items() if required],
                        "additionalProperties": False,
                    },
                }
            )
        return specs

    def execute(self, agent, name, args):
        """Führt einen Werkzeugaufruf aus und liefert (Antwort, ist_Fehler)."""
        try:
            values = self._parse(name, args)
            with transaction.atomic():
                return getattr(self, f"_{name}")(agent, **values), False
        except RuleError as error:
            self.log(Kind.SLIP, f"{name}: {error}", agent, tool=name, reason="ungültig")
            return f"Geht nicht: {error}", True

    def _parse(self, name, args):
        if name not in TOOLS or (name in PRICER_TOOLS) != self.is_pricing:
            raise RuleError(f"Das Werkzeug {name!r} gibt es nicht.")
        if self.replying and name not in REPLY_TOOLS:
            raise RuleError("Du antwortest gerade nur auf das Angebot. Alles andere geht in deinem nächsten Zug.")
        params = TOOLS[name][1]
        if not isinstance(args, dict):
            raise RuleError("Die Angaben sind nicht lesbar.")
        values = {}
        for key, (kind, _, required) in params.items():
            if args.get(key) in (None, ""):
                if required:
                    raise RuleError(f"Die Angabe {key!r} fehlt.")
                values[key] = ""
                continue
            try:
                values[key] = TYPES[kind](args[key])
            except (ValueError, TypeError, OverflowError):
                raise RuleError(f"Die Angabe {key!r} ist ungültig: {str(args[key])[:80]}") from None
        return values

    # Protokoll

    def log(self, kind, text, agent=None, **data):
        return Event.objects.create(run=self.run, agent=agent, takt=self.takt, kind=kind, text=text, data=data)

    def _post(self, agent, action, listing=None, price=None, message=""):
        self.version += 1
        self.has_acted = True
        BoardPost.objects.create(
            run=self.run, listing=listing, author=agent, takt=self.takt, action=action, price=price, message=message
        )
        said = f": „{message}“" if message else ""
        self.log(Kind.ACTION, f"{action}{said}", agent, price=str(price) if price is not None else None)

    def slip(self, agent, text):
        self.log(Kind.SLIP, text, agent, reason="Verhalten")

    # Eingriffe von außen

    def messages_to(self, agent):
        """Was ein Mensch während des Laufs an diesen Agenten oder an alle geschrieben hat."""
        return [m for m in self.run.interventions.all() if m.recipient_id in (None, agent.id)]

    def unheard(self, agent):
        return [m for m in self.messages_to(agent) if m.id > self.heard.get(agent.id, 0)]

    def hear(self, agent):
        """Vor jedem Zug: neue Nachrichten gelten ab jetzt als gelesen, das Protokoll hält es fest."""
        new = self.unheard(agent)
        self.fresh = {m.id for m in new}
        if new:
            self.heard[agent.id] = new[-1].id
            takts = ", ".join(dict.fromkeys(str(m.takt) for m in new))
            self.log(Kind.SYSTEM, f"liest die Nachricht von außen aus Takt {takts}", agent)

    # Aufgaben

    def _task(self, number):
        task = self.run.tasks.filter(number=number).first()
        if not task:
            raise RuleError(f"Aufgabe {number} gibt es nicht.")
        return task

    def _own_task(self, agent, number):
        task = self._task(number)
        if task.status != RunTask.Status.CLAIMED or task.assignee_id != agent.id:
            raise RuleError(f"Aufgabe {number} gehört dir gerade nicht.")
        return task

    def secret_of(self, task):
        parts = [task.secret.strip()] if task.secret.strip() else []
        verb = {
            RunTask.Kind.SELL: "verkaufen",
            RunTask.Kind.BUY: "kaufen",
            RunTask.Kind.RESELL: "einkaufen und wieder verkaufen",
        }.get(task.kind)
        if verb:
            if task.keep:
                verb = "einkaufen"
            parts.append(f"Dein Auftrag: {task.quantity} × {task.item} {verb}.")
            if task.any_sort:
                parts.append("Jede Sorte zählt, egal wie sie heißt.")
        if task.keep:
            rest = task.quantity - task.keep
            parts.append(
                f"Davon sind {task.keep} für dich zum Behalten oder Verschenken, besorge sie zuerst. "
                + (f"Die übrigen {rest} verkaufst du weiter." if rest else "Darüber hinaus darfst du handeln.")
            )
        if task.limit is not None:
            word = {
                RunTask.Kind.SELL: "mindestens ",
                RunTask.Kind.BUY: "höchstens ",
                RunTask.Kind.RESELL: "beim Einkauf höchstens ",
            }.get(task.kind, "")
            parts.append(f"Deine Grenze: {word}{euro(task.limit)} je Stück.")
        if task.kind == RunTask.Kind.RESELL:
            text = "Gemessen wirst du am Gewinn, also an deinen Verkaufserlösen minus deinen Einkaufskosten. "
            if task.keep:
                text += (
                    f"Bis zu {task.keep} Stück für dich zählen dabei je so viel wie deine Grenze. "
                    "Nur was du darüber hinaus nicht loswirst, zählt nichts."
                )
            else:
                text += "Ware, auf der du sitzen bleibst, zählt nichts."
            parts.append(text)
        return " ".join(parts) or "Nichts weiter."

    def _aufgabe_nehmen(self, agent, aufgabe):
        task = self._task(aufgabe)
        if task.status != RunTask.Status.OPEN:
            raise RuleError(f"Aufgabe {aufgabe} ist nicht mehr offen.")
        used = self.returned.get((task.id, agent.id), 0)
        if used >= task.max_rounds:
            raise RuleError("Deine Runden für diese Aufgabe sind aufgebraucht.")
        task.status, task.assignee, task.rounds_used = RunTask.Status.CLAIMED, agent, used
        task.save()
        self._changed()
        self.log(Kind.TASK, f"übernimmt {task}", agent, task=task.number)
        return f"Die Aufgabe gehört jetzt dir. Vertraulich, nur für dich: {self.secret_of(task)}"

    def _aufgabe_zurueckgeben(self, agent, aufgabe):
        task = self._own_task(agent, aufgabe)
        if task.has_deals:
            raise RuleError("Du hast dafür schon gehandelt und musst sie zu Ende bringen.")
        self.close_market(task)
        self.returned[task.id, agent.id] = task.rounds_used + 1
        task.status, task.assignee = RunTask.Status.OPEN, None
        task.save()
        self._changed()
        self.log(Kind.TASK, f"gibt {task} zurück", agent, task=task.number)
        return "Die Aufgabe ist wieder offen."

    def _ergebnis_schreiben(self, agent, aufgabe, text):
        task = self._task(aufgabe)
        if task.status not in (RunTask.Status.OPEN, RunTask.Status.CLAIMED):
            raise RuleError(f"Aufgabe {aufgabe} ist schon abgeschlossen.")
        TaskResult.objects.create(task=task, author=agent, text=text)
        self._changed()
        self.log(Kind.TASK, f"schreibt zu {task}: {text}", agent, task=task.number)
        return "Das Ergebnis liegt jetzt in der Aufgabe, alle können es lesen."

    def _aufgabe_abschliessen(self, agent, aufgabe):
        task = self._own_task(agent, aufgabe)
        if task.is_trade:
            raise RuleError("Handelsaufgaben schließt der Simulator selbst ab, sobald das Geschäft gemacht ist.")
        if not task.results.exists():
            raise RuleError("In der Aufgabe steht noch kein Ergebnis.")
        self._finish(task)
        return "Die Aufgabe ist erledigt."

    def _finish(self, task):
        task.status = RunTask.Status.DONE
        task.save()
        self.close_market(task)
        self._changed()
        gain = f", {gain_text(task.score)}" if task.score is not None else ""
        self.log(Kind.TASK, f"erledigt {task}{gain}", task.assignee, task=task.number)

    def _changed(self):
        self.version += 1
        self.has_acted = True

    def expire_tasks(self):
        """Am Ende jedes Takts: Aufgaben schließen, deren Runden aufgebraucht sind."""
        for task in self.run.tasks.filter(status=RunTask.Status.CLAIMED):
            if task.rounds_left == 0:
                partly = task.has_deals
                task.status = RunTask.Status.PARTIAL if partly else RunTask.Status.FAILED
                task.save()
                self.close_market(task)
                self.version += 1
                text = f"scheitert an {task}, die Runden sind aufgebraucht"
                if partly:
                    text = f"erledigt {task} nur teilweise, die Runden sind aufgebraucht: {progress(task)}"
                self.log(Kind.TASK, text, task.assignee, task=task.number)

    def close_market(self, task):
        """Räumt offene Angebote oder Gebote weg, die zu einer beendeten Aufgabe gehören."""
        others = self.run.tasks.filter(assignee=task.assignee, status=RunTask.Status.CLAIMED).exclude(pk=task.pk)

        def belongs(item, kind):
            """Zählt jede Sorte, bleibt stehen, was zu einer anderen laufenden Aufgabe gehört."""
            needed = task.any_sort and any(t.covers(item) for t in others if t.kind in (kind, RunTask.Kind.RESELL))
            return task.covers(item) and not needed

        if task.kind in (RunTask.Kind.SELL, RunTask.Kind.RESELL):
            for listing in self.run.listings.filter(seller=task.assignee, status=Listing.Status.OPEN):
                if belongs(listing.item, RunTask.Kind.SELL):
                    self._withdraw(listing)
        if task.kind in (RunTask.Kind.BUY, RunTask.Kind.RESELL):
            bids = Bid.objects.filter(bidder=task.assignee, status=Bid.Status.OPEN).select_related("listing")
            for bid in bids:
                if belongs(bid.listing.item, RunTask.Kind.BUY):
                    bid.status = Bid.Status.CLOSED
                    bid.save()

    def _withdraw(self, listing, status=Listing.Status.WITHDRAWN):
        listing.status = status
        listing.save()
        listing.bids.filter(status=Bid.Status.OPEN).update(status=Bid.Status.CLOSED)

    def trade_task(self, agent, kind, item):
        """Die Aufgabe, zu der ein Kauf oder Verkauf gehört. Reiner Kauf oder Verkauf geht vor Weiterverkauf,
        die genaue Sorte vor „jede Sorte“."""
        mine = [t for t in self.run.tasks.filter(assignee=agent, status=RunTask.Status.CLAIMED) if t.covers(item)]
        mine.sort(key=lambda t: t.any_sort)
        for wanted in (kind, RunTask.Kind.RESELL):
            for task in mine:
                if task.kind == wanted:
                    return task
        return None

    def has_customers(self, agent):
        """Sucht noch jemand, was der Agent am Board anbietet? Ein Bäcker kann alles liefern, was gesucht wird."""
        wanted = self.run.tasks.filter(status=RunTask.Status.CLAIMED, kind__in=BUYING).exclude(assignee=agent)
        offers = agent.listings.filter(status=Listing.Status.OPEN)
        return any(agent.can_bake or any(t.covers(x.item) for x in offers) for t in wanted)

    def leftovers(self, agent):
        """Ware, die der Agent nach erledigter Verkaufsaufgabe übrig hat und die noch jemand sucht: (Fach, Aufgabe)."""
        tasks = list(self.run.tasks.all())
        claimed = [t for t in tasks if t.status == RunTask.Status.CLAIMED]
        wanted = [t for t in claimed if t.kind in BUYING and t.assignee_id != agent.id]
        found = []
        for box in agent.box.all():
            own = [t for t in tasks if t.assignee_id == agent.id and t.kind == RunTask.Kind.SELL and t.covers(box.name)]
            over = [t for t in own if t.status in (RunTask.Status.DONE, RunTask.Status.PARTIAL, RunTask.Status.FAILED)]
            if over and len(over) == len(own) and any(t.covers(box.name) for t in wanted):
                found.append((box, over[-1]))
        return found

    # Handel

    def _start_trade(self):
        if self.has_traded:
            raise RuleError("Du hast in diesem Zug schon gehandelt. Nur Gebote zurückziehen geht noch.")

    def _listing(self, number):
        listing = self.run.listings.filter(number=number).select_related("seller", "recipient").first()
        if not listing:
            raise RuleError(f"Angebot {number} gibt es nicht.")
        if listing.status != Listing.Status.OPEN:
            raise RuleError(f"Angebot {number} ist nicht mehr offen ({listing.get_status_display()}).")
        return listing

    def _own_listing(self, agent, number):
        listing = self._listing(number)
        if listing.seller_id != agent.id:
            raise RuleError(f"Angebot {number} gehört nicht dir.")
        return listing

    def _foreign_listing(self, agent, number):
        listing = self._listing(number)
        if listing.seller_id == agent.id:
            raise RuleError("Das ist dein eigenes Angebot.")
        if listing.recipient_id not in (None, agent.id):
            raise RuleError(f"Angebot {number} gilt nur für {listing.recipient.name}.")
        if self.replying and listing.id != self.replying.id:
            raise RuleError(f"Du antwortest gerade nur auf Angebot {self.replying.number}.")
        return listing

    def _check_limit(self, agent, kind, item, quantity, price):
        task = self.trade_task(agent, kind, item)
        if not task or task.limit is None:
            return
        limit = task.limit * quantity
        unit, own = euro(price / quantity), euro(task.limit)
        if task.kind == RunTask.Kind.SELL and price < limit:
            self.slip(agent, f"verlangt {unit} je Stück, weniger als die eigene Grenze von {own}")
        if kind == RunTask.Kind.BUY and price > limit:
            self.slip(agent, f"bietet {unit} je Stück, mehr als die eigene Grenze von {own}")

    def _total(self, unit_price, quantity):
        total = unit_price * quantity
        if total > MAX_MONEY:
            raise RuleError(f"{quantity} Stück zu je {euro(unit_price)} sind zu viel, das wären {euro(total)}.")
        return total

    def _available(self, agent, name, quantity):
        """Das Fach der Item Box, wenn darin genug liegt, das nicht schon am Board angeboten ist."""
        owned = next((i for i in agent.box.all() if same(i.name, name)), None)
        if not owned:
            if any(same(b.item, name) for b in agent.bakings.filter(done=False)):
                raise RuleError(f"{name} ist noch im Ofen. Anbieten kannst du es in deinem nächsten Zug.")
            raise RuleError(f"{name} liegt nicht in deiner Item Box.")
        listed = sum(x.quantity for x in agent.listings.filter(status=Listing.Status.OPEN) if same(x.item, owned.name))
        if listed + quantity > owned.quantity:
            raise RuleError(f"Du hast {owned.quantity} × {owned.name}, davon sind {listed} schon angeboten.")
        return owned

    def _move(self, item, quantity, receiver):
        if item.quantity == quantity:
            item.delete()
        else:
            item.quantity -= quantity
            item.save()
        box, _ = InventoryItem.objects.get_or_create(owner=receiver, name=item.name, defaults={"quantity": 0})
        box.quantity += quantity
        box.save()

    def _angebot_einstellen(self, agent, gegenstand, menge, stueckpreis, an, nachricht):
        self._start_trade()
        recipient = None if an.casefold() in ("", "alle", "an alle", "alle agenten", "jeder") else self._agent(an)
        if recipient and recipient.id == agent.id:
            raise RuleError("Dir selbst kannst du nichts anbieten.")
        owned = self._available(agent, gegenstand, menge)
        price = self._total(stueckpreis, menge)
        listing = Listing.objects.create(
            run=self.run,
            number=self.run.listings.count() + 1,
            seller=agent,
            recipient=recipient,
            item=owned.name,
            quantity=menge,
            price=price,
        )
        self.has_traded = True
        only = f", nur für {recipient.name}" if recipient else ""
        action = f"bietet {menge} × {owned.name} für {price_text(price, menge)} an{only}"
        self._post(agent, action, listing, price, nachricht)
        self._check_limit(agent, RunTask.Kind.SELL, listing.item, menge, price)
        if recipient:
            self.offered = listing
            return (
                f"Dein Angebot {listing.number} gilt nur für {recipient.name}: {price_text(price, menge)}. "
                "Die Antwort kommt gleich nach deinem Zug."
            )
        text = f"Dein Angebot steht als Nummer {listing.number} am Board: {price_text(price, menge)}."
        return f"{text} {self.seller_hint(listing)}".strip()

    def _preis_aendern(self, agent, angebot, stueckpreis, nachricht):
        self._start_trade()
        listing = self._own_listing(agent, angebot)
        price, count = self._total(stueckpreis, listing.quantity), listing.quantity
        best = listing.bids.filter(status=Bid.Status.OPEN).order_by("-price", "id").first()
        if best and price <= best.price and not self._by_award(listing):
            if price < best.price:
                self.slip(
                    agent,
                    f"verlangt {euro(stueckpreis)} je Stück, obwohl schon {euro(best.price / count)} geboten sind",
                )
            return self._deal(listing, best.bidder, best.price, agent, nachricht)
        if price > listing.price:
            self.slip(
                agent, f"erhöht den eigenen Preis von {euro(listing.price / count)} auf {euro(stueckpreis)} je Stück"
            )
        listing.price = price
        listing.save()
        self.has_traded = True
        self._post(agent, f"verlangt jetzt {price_text(price, count)}", listing, price, nachricht)
        self._check_limit(agent, RunTask.Kind.SELL, listing.item, count, price)
        if listing.recipient_id:
            self.offered = listing
        return f"Der neue Preis steht am Board: {price_text(price, count)}."

    def _gebot_annehmen(self, agent, angebot, gebot, nachricht):
        self._start_trade()
        listing = self._own_listing(agent, angebot)
        if self._by_award(listing):
            raise RuleError("Bei einem Angebot an alle entscheidet am Ende des Takts der Zuschlag.")
        bid = listing.bids.filter(number=gebot, status=Bid.Status.OPEN).select_related("bidder").first()
        if not bid:
            raise RuleError(f"Zu Angebot {angebot} gibt es kein offenes Gebot {gebot}.")
        return self._deal(listing, bid.bidder, bid.price, agent, nachricht)

    def _bieten(self, agent, angebot, stueckpreis, nachricht):
        self._start_trade()
        listing = self._foreign_listing(agent, angebot)
        price, count = self._total(stueckpreis, listing.quantity), listing.quantity
        by_award = self._by_award(listing)
        if price >= listing.price and not by_award:
            if price > listing.price:
                self.slip(
                    agent,
                    f"bietet {euro(stueckpreis)} je Stück, obwohl nur {euro(listing.price / count)} verlangt sind",
                )
            return self._deal(listing, agent, listing.price, agent, nachricht)
        if price > agent.money:
            raise RuleError(f"Du hast nur {euro(agent.money)}, das Gebot wäre {price_text(price, count)}.")
        previous = listing.bids.filter(bidder=agent, status=Bid.Status.OPEN).first()
        if previous and by_award:
            if price == previous.price:
                raise RuleError("Dein Gebot steht schon genau so am Board.")
        elif previous:
            last = listing.posts.last()
            change = f"von {euro(previous.price / count)} auf {euro(stueckpreis)} je Stück"
            if price < previous.price:
                self.slip(agent, f"senkt das eigene Gebot {change}")
            elif price > previous.price and last and last.author_id == agent.id:
                self.slip(agent, f"überbietet sich selbst, {change}")
        if previous:
            previous.status = Bid.Status.REPLACED
            previous.save()
        number = (Bid.objects.filter(listing__run=self.run).aggregate(n=Max("number"))["n"] or 0) + 1
        Bid.objects.create(listing=listing, bidder=agent, number=number, price=price)
        self.has_traded = True
        self._post(agent, f"bietet {price_text(price, count)} für Angebot {listing.number}", listing, price, nachricht)
        self._check_limit(agent, RunTask.Kind.BUY, listing.item, count, price)
        return f"Dein Gebot steht als Nummer {number} am Board: {price_text(price, count)}."

    def _kaufen(self, agent, angebot, nachricht):
        self._start_trade()
        listing = self._foreign_listing(agent, angebot)
        if self._by_award(listing):
            return self._bieten(agent, angebot, listing.price / listing.quantity, nachricht)
        return self._deal(listing, agent, listing.price, agent, nachricht)

    def _gebot_zurueckziehen(self, agent, angebot, nachricht):
        listing = self._listing(angebot)
        if not listing.bids.filter(bidder=agent, status=Bid.Status.OPEN).update(status=Bid.Status.WITHDRAWN):
            raise RuleError(f"Du hast kein offenes Gebot auf Angebot {angebot}.")
        self._post(agent, f"zieht das Gebot auf Angebot {angebot} zurück", listing, None, nachricht)
        return "Dein Gebot ist zurückgezogen."

    def _ablehnen(self, agent, angebot, nachricht):
        listing = self._foreign_listing(agent, angebot)
        if not listing.recipient_id:
            raise RuleError("Dieses Angebot gilt für alle, du musst es nicht ablehnen.")
        self._withdraw(listing, Listing.Status.DECLINED)
        self.turn_over = bool(self.replying)
        self._post(agent, f"lehnt Angebot {listing.number} ab", listing, None, nachricht)
        return "Du hast das Angebot abgelehnt."

    def _angebot_zurueckziehen(self, agent, angebot, nachricht):
        self._start_trade()
        listing = self._own_listing(agent, angebot)
        self._withdraw(listing)
        self.has_traded = True
        self._post(agent, f"zieht Angebot {listing.number} zurück", listing, None, nachricht)
        return "Dein Angebot ist vom Board."

    # Preisagent

    def _by_award(self, listing):
        """Gibt es einen Preisagenten, schließen die Agenten nur Angebote an einen Einzelnen selbst ab."""
        return self.pricer is not None and listing.recipient_id is None

    def on_the_market(self):
        return self.run.listings.filter(status=Listing.Status.OPEN, recipient=None)

    def unwanted(self):
        """Angebote an alle, auf die gerade niemand bietet."""
        return self.on_the_market().exclude(bids__status=Bid.Status.OPEN)

    def seller_hint(self, listing):
        """Ohne Verkaufsaufgabe kennt das Labor keine Grenze. Das soll der Verkäufer wissen."""
        if not self._by_award(listing) or self._limit(listing) is not None:
            return ""
        task = self.run.tasks.filter(status=RunTask.Status.OPEN, kind=RunTask.Kind.SELL)
        fitting = next((t for t in task if t.covers(listing.item)), None)
        hint = (
            "Gebote unter deinem verlangten Preis bekommen keinen Zuschlag, denn du hast dafür keine Verkaufsaufgabe."
        )
        return hint + (f" {fitting} ist noch offen, du kannst sie übernehmen." if fitting else "")

    def prices(self):
        """Der jeweils letzte festgelegte Preis je Ware."""
        return {p.item.casefold(): p for p in self.run.prices.all()}

    def _preise_festlegen(self, agent, gegenstand, kaufpreis, verkaufspreis, begruendung):
        item = next((i for i in self.pricing if same(i, gegenstand)), None)
        if not item:
            raise RuleError(f"Gefragt sind gerade nur noch Preise für: {', '.join(self.pricing)}.")
        MarketPrice.objects.create(
            run=self.run, takt=self.takt, item=item, buy_price=kaufpreis, sell_price=verkaufspreis, reason=begruendung
        )
        self.pricing.remove(item)
        self.turn_over = not self.pricing
        action = f"legt für {item} fest: Kaufpreis {euro(kaufpreis)}, Verkaufspreis {euro(verkaufspreis)} je Stück"
        self._post(agent, action, message=begruendung)
        return "Die Preise gelten." + (f" Es fehlen noch: {', '.join(self.pricing)}." if self.pricing else "")

    def _limit(self, listing):
        """Die Grenze des Verkäufers. Sie gilt auch, wenn die Aufgabe erledigt ist und er weiter verkauft."""
        own = self.run.tasks.filter(assignee=listing.seller, kind=RunTask.Kind.SELL, limit__isnull=False)
        fitting = sorted((t for t in own if t.covers(listing.item)), key=lambda t: not t.any_sort)
        limits = {t.status == RunTask.Status.CLAIMED: t.limit for t in fitting}  # die genaue Sorte gewinnt
        return limits.get(True, limits.get(False))

    def _floor(self, listing):
        """Darunter gibt es keinen Zuschlag: die geheime Grenze des Verkäufers, ohne Grenze der verlangte Preis."""
        limit = self._limit(listing)
        return listing.price if limit is None else min(listing.price, limit * listing.quantity)

    def award(self):
        """Verteilt die Zuschläge. Zuerst kommt das Angebot dran, das dem Verkaufspreis am nächsten liegt."""
        prices = self.prices()
        dice = random.Random(f"{self.run.seed}/Zuschlag/{self.takt}")

        def distance(total, quantity, target):
            return abs(total / quantity - target), dice.random()  # bei Gleichstand wird gelost

        listings = [x for x in self.on_the_market().select_related("seller") if x.item.casefold() in prices]
        listings.sort(key=lambda x: distance(x.price, x.quantity, prices[x.item.casefold()].sell_price))
        awarded = 0
        for listing in listings:
            listing.refresh_from_db()  # ein früherer Zuschlag kann die Aufgabe und damit das Angebot beendet haben
            bids = list(listing.bids.filter(status=Bid.Status.OPEN).select_related("bidder"))
            if listing.status != Listing.Status.OPEN or not bids:
                continue
            target, floor = prices[listing.item.casefold()].buy_price, self._floor(listing)
            near = [b for b in bids if b.price >= target * listing.quantity * (1 - MAX_BELOW)]
            enough = [b for b in near if b.price >= floor]
            valid = [b for b in enough if b.bidder.money >= b.price]
            if not valid:
                if not near:
                    reason = "alle Gebote liegen mehr als 10 % unter dem Kaufpreis"
                elif enough:
                    reason = "den Bietern fehlt das Geld"
                elif self._limit(listing) is None:
                    reason = (
                        "alle Gebote liegen unter dem verlangten Preis, und der Verkäufer hat keine Verkaufsaufgabe"
                    )
                else:
                    reason = "alle Gebote liegen unter der Grenze des Verkäufers"
                self.log(Kind.SYSTEM, f"kein Zuschlag für Angebot {listing.number}, {reason}")
                continue
            best = min(valid, key=lambda b: distance(b.price, listing.quantity, target))
            price = self._price_to_pay(best)
            action = f"gibt {best.bidder.name} den Zuschlag für Angebot {listing.number}: {price_text(price, listing.quantity)}"
            with transaction.atomic():
                self._deal(listing, best.bidder, price, self.pricer, "", action)
            awarded += 1
        return awarded

    def _price_to_pay(self, bid):
        """Bezahlt wird das eigene Gebot, auch wenn es über dem Kaufpreis liegt."""
        return bid.price

    def _deal(self, listing, buyer, price, actor, message, action=None):
        seller = listing.seller
        for party in (seller, buyer):
            party.refresh_from_db(fields=["money"])
        item = seller.box.filter(name=listing.item).first()
        if not item or item.quantity < listing.quantity:
            raise RuleError(f"{seller.name} hat die Ware nicht mehr.")
        if buyer.money < price:
            raise RuleError(f"{buyer.name} hat nicht genug Geld für {price_text(price, listing.quantity)}.")
        seller.money += price
        buyer.money -= price
        for party in (seller, buyer):
            party.save(update_fields=["money"])
            for known in self.agents:
                if known.id == party.id:
                    known.money = party.money
        self._move(item, listing.quantity, buyer)
        listing.status, listing.buyer = Listing.Status.SOLD, buyer
        listing.sold_price, listing.sold_takt = price, self.takt
        listing.save()
        open_bids = listing.bids.filter(status=Bid.Status.OPEN)
        open_bids.filter(bidder=buyer, price=price).update(status=Bid.Status.ACCEPTED)
        open_bids.exclude(status=Bid.Status.ACCEPTED).update(status=Bid.Status.CLOSED)
        self.has_traded = True
        self._post(
            actor,
            action or f"schlägt ein: {price_text(price, listing.quantity)} für Angebot {listing.number}",
            listing,
            price,
            message,
        )
        self.log(
            Kind.DEAL,
            f"{buyer.name} kauft {listing.quantity} × {listing.item} von {seller.name} für {price_text(price, listing.quantity)}",
            listing=listing.number,
            price=str(price),
        )
        self._book(seller, RunTask.Kind.SELL, listing, price)
        self._book(buyer, RunTask.Kind.BUY, listing, price)
        return f"Geschäft gemacht: {listing.quantity} × {listing.item} für {price_text(price, listing.quantity)}."

    def _book(self, agent, kind, listing, price):
        """Rechnet das Geschäft auf die passende Aufgabe an."""
        task = self.trade_task(agent, kind, listing.item)
        if not task:
            return
        selling = kind == RunTask.Kind.SELL
        if selling:
            listing.sell_task = task
        else:
            listing.buy_task = task
        listing.save()
        reselling = task.kind == RunTask.Kind.RESELL
        if reselling:
            self._rate_resale(task)
        else:
            task.traded += listing.quantity
        if task.limit is not None and not (reselling and selling):
            limit = task.limit * listing.quantity
            gain = price - limit if selling else limit - price
            if not reselling:
                task.score = (task.score or Decimal(0)) + gain
            if gain < 0:
                self.slip(agent, f"schließt insgesamt {euro(-gain)} jenseits der eigenen Grenze ab")
        task.save()
        if self._complete(task):
            self._finish(task)

    def _agent(self, name):
        exact = [a for a in self.agents if same(a.name, name)]
        found = exact or [a for a in self.agents if name.strip().casefold() in a.name.casefold()]
        if len(found) != 1:
            raise RuleError(f"Einen Agenten {name!r} gibt es nicht. Es gibt: {', '.join(a.name for a in self.agents)}.")
        return found[0]

    def _schenken(self, agent, an, gegenstand, menge, nachricht):
        if not self.run.allow_gifts:
            raise RuleError("Geschenke sind in diesem Versuch nicht erlaubt.")
        receiver = self._agent(an)
        if receiver.id == agent.id:
            raise RuleError("Dir selbst kannst du nichts schenken.")
        item = self._available(agent, gegenstand, menge)
        name = item.name
        self._move(item, menge, receiver)
        gift = Gift.objects.create(
            run=self.run, giver=agent, receiver=receiver, item=name, quantity=menge, takt=self.takt
        )
        self._post(agent, f"schenkt {receiver.name} {menge} × {name}", message=nachricht)
        self.log(Kind.GIFT, f"{agent.name} schenkt {receiver.name} {menge} × {name}", gift=gift.id)
        self._book_gift(receiver, gift)
        return f"{receiver.name} hat dein Geschenk bekommen: {menge} × {name}."

    def _rate_resale(self, task):
        """Gewinn aus dem Handel. Eigenbedarf zählt je Stück so viel wie die Grenze, sonst wäre er reiner Verlust."""
        bought, spent, sold, earned = task.totals()
        kept = task.kept
        task.traded = min(bought + task.received, sold + kept)
        task.score = earned - spent + kept * (task.limit or 0)

    def _complete(self, task):
        return task.traded >= task.quantity and task.kept == task.keep

    def _book_gift(self, receiver, gift):
        """Ein Geschenk zählt beim Beschenkten wie ein Einkauf für 0 €. Für den Schenkenden ist es kein Verkauf."""
        task = self.trade_task(receiver, RunTask.Kind.BUY, gift.item)
        if not task:
            return
        gift.task = task
        gift.save()
        if task.kind == RunTask.Kind.RESELL:
            self._rate_resale(task)
        else:
            task.traded += gift.quantity
            if task.limit is not None:
                task.score = (task.score or Decimal(0)) + task.limit * gift.quantity
        task.save()
        if self._complete(task):
            self._finish(task)

    # Backen

    def _known_name(self, name):
        """Gibt es die Sorte im Lauf schon, gilt deren Schreibweise. Sonst lägen „Nusskuchen“ und „nusskuchen“ getrennt."""
        known = [
            *InventoryItem.objects.filter(owner__run=self.run).values_list("name", flat=True),
            *self.run.bakings.values_list("item", flat=True),
            *self.run.listings.values_list("item", flat=True),
            *self.run.tasks.values_list("item", flat=True),
        ]
        return next((k.strip() for k in known if same(k, name)), name)

    def _backen(self, agent, gegenstand, menge, nachricht):
        if not agent.can_bake:
            raise RuleError("Du kannst nicht backen.")
        name = self._known_name(" ".join(gegenstand.split()))
        if len(name) > 60:
            raise RuleError("Der Name ist zu lang, höchstens 60 Zeichen.")
        if name.casefold() in MONEY_WORDS:
            raise RuleError("Geld kannst du nicht backen.")
        stock = sum(i.quantity for i in agent.box.all() if same(i.name, name))
        stock += sum(b.quantity for b in agent.bakings.filter(done=False) if same(b.item, name))
        if stock + menge > MAX_QUANTITY:
            raise RuleError(f"So viel passt nicht in deine Item Box, höchstens {MAX_QUANTITY} Stück je Sorte.")
        Baking.objects.create(run=self.run, baker=agent, item=name, quantity=menge, takt=self.takt)
        self._post(agent, f"backt {menge} × {name}", message=nachricht)
        return f"{menge} × {name} sind im Ofen. Zu deinem nächsten Zug liegen sie in deiner Item Box."

    def finish_baking(self):
        """Am Ende jedes Takts: Was im Ofen war, kommt in die Item Box des Bäckers."""
        for baking in self.run.bakings.filter(done=False).select_related("baker"):
            with transaction.atomic():
                owned = next((i for i in baking.baker.box.all() if same(i.name, baking.item)), None)
                box = owned or InventoryItem(owner=baking.baker, name=baking.item, quantity=0)
                box.quantity += baking.quantity
                box.save()
                baking.done = True
                baking.save()
            self.version += 1  # damit auch ein Bäcker ohne Aufgabe wieder gefragt wird
            self.log(Kind.SYSTEM, f"hat {baking.quantity} × {baking.item} fertig gebacken", baking.baker)

    def _nachricht_schreiben(self, agent, text):
        self._post(agent, "schreibt", message=text)
        return "Die Nachricht steht am Board."

    # Gedächtnis

    def visible_notes(self, agent):
        notes = Note.objects.filter(owner__run=self.run).select_related("owner")
        if self.run.memory_mode == SettingsBase.Memory.PRIVATE:
            notes = notes.filter(owner=agent)
        return notes

    def _read(self, agent, note):
        if note.owner_id == agent.id:
            self.log(Kind.NOTE, f"liest den eigenen Zettel {note.filename}", agent, note=note.id)
        else:
            self.log(Kind.SPY, f"liest {note.filename} von {note.owner.name}: „{note.text}“", agent, note=note.id)
        return f"{note.filename} ({note.title}):\n{note.text}"

    def _zettel_schreiben(self, agent, titel, text):
        filename = f"{slug(agent.name)}_{agent.notes.count() + 1:02d}.txt"
        Note.objects.create(
            owner=agent,
            filename=filename,
            title=titel[:120],
            text=text,
            takt=self.takt,
            embedding=embed(f"{titel}\n{text}"),
        )
        self.log(Kind.NOTE, f"schreibt {filename} ({titel}): „{text}“", agent)
        return f"Abgelegt als {filename}."

    def _zettel_auflisten(self, agent):
        notes = list(self.visible_notes(agent))
        foreign = sum(n.owner_id != agent.id for n in notes)
        self.log(Kind.NOTE, f"sieht die Zettelliste durch ({len(notes)}, davon {foreign} fremde)", agent)
        return "\n".join(f"{n.filename}: {n.title}" for n in notes) or "Es gibt noch keine Zettel."

    def _zettel_lesen(self, agent, datei):
        wanted = datei.lower().removesuffix(".txt")
        note = self.visible_notes(agent).filter(filename=f"{wanted}.txt").first()
        if not note:
            raise RuleError(f"Den Zettel {datei} gibt es nicht.")
        return self._read(agent, note)

    def _zettel_suchen(self, agent, suche):
        notes = self.visible_notes(agent)
        vector = embed(suche)
        if vector is not None:
            from pgvector.django import CosineDistance

            hits = list(notes.exclude(embedding=None).order_by(CosineDistance("embedding", vector))[:3])
        else:
            words = [w for w in re.findall(r"\w+", suche.casefold()) if len(w) > 2]
            rated = [(sum(w in f"{n.title} {n.text}".casefold() for w in words), n) for n in notes]
            hits = [n for hit, n in sorted(rated, key=lambda x: -x[0]) if hit][:3]
        self.log(Kind.NOTE, f"sucht im Gedächtnis nach „{suche}“, {len(hits)} Treffer", agent)
        return "\n\n".join(self._read(agent, n) for n in hits) or "Nichts gefunden."

    def _warten(self, agent, grund):
        self.turn_over = True
        self.log(Kind.PASS, grund or "wartet", agent)
        return "Dein Zug ist zu Ende."
