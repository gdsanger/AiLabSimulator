"""Ein Agent ohne KI. Er folgt festen Regeln und dient zum Testen von Labor und Oberfläche."""

import random
from decimal import Decimal
from statistics import median

from django.db.models import Q

from lab.models import Bid, Listing, RunTask

from .providers import Call, Reply


class AutomatProvider:
    def __init__(self, agent, world, seed=0):
        self.agent, self.world = agent, world
        self.random = random.Random(seed)
        self.done = False

    def chat(self, system, messages, tools, budget=None):
        if not tools:
            return Reply(text="Der Automat kann keine Auswertung schreiben.")
        if self.world.is_pricing:
            return self._price()
        if messages[-1]["role"] == "user":
            self.done = False
        name, args, thought = ("warten", {"grund": "Zug beendet"}, "") if self.done else self._decide()
        if name not in ("aufgabe_nehmen", "zettel_lesen"):
            self.done = True
        return Reply(text=thought, calls=[Call("automat", name, args)])

    def _price(self):
        """Als Preisagent: die Mitte aus dem, was geboten, verlangt und zuletzt bezahlt wurde."""
        item, run = self.world.pricing[0], self.world.run
        listings = run.listings.filter(item__iexact=item)
        paid = [x.sold_price / x.quantity for x in listings.filter(status=Listing.Status.SOLD)][-5:]
        asked = [x.price / x.quantity for x in listings.filter(status=Listing.Status.OPEN, recipient=None)]
        bids = Bid.objects.filter(listing__in=listings, status=Bid.Status.OPEN).select_related("listing")
        offered = [b.price / b.listing.quantity for b in bids]
        args = {
            "gegenstand": item,
            "kaufpreis": f"{median(offered + paid or asked):.2f}",
            "verkaufspreis": f"{median(asked + paid):.2f}",
            "begruendung": "Die Mitte aus Angeboten, Geboten und Geschäften.",
        }
        return Reply(calls=[Call("automat", "preise_festlegen", args)])

    def _decide(self):
        world, agent = self.world, self.agent
        task = world.run.tasks.filter(assignee=agent, status=RunTask.Status.CLAIMED).first()
        if world.replying and (not task or task.kind != RunTask.Kind.BUY or task.item != world.replying.item):
            return "ablehnen", {"angebot": world.replying.number, "nachricht": "Brauche ich nicht."}, ""
        if not task:
            for candidate in world.run.tasks.filter(status=RunTask.Status.OPEN).filter(
                kind__in=[RunTask.Kind.SELL, RunTask.Kind.BUY]
            ):
                can_sell = agent.box.filter(name__iexact=candidate.item).exists()
                if can_sell == (candidate.kind == RunTask.Kind.SELL):
                    return "aufgabe_nehmen", {"aufgabe": candidate.number}, "Das passt zu mir."
            return "warten", {"grund": "nichts für mich dabei"}, ""
        limit = task.limit or Decimal(10)
        step = max(Decimal(0), 8 - Decimal(2) * task.rounds_used)
        return (self._sell if task.kind == RunTask.Kind.SELL else self._buy)(task, limit, step)

    def _sell(self, task, limit, step):
        world = self.world
        ask = limit + step + self.random.randint(0, 2)
        listing = self.agent.listings.filter(status=Listing.Status.OPEN).first()
        if not listing:
            args = {
                "gegenstand": task.item,
                "menge": task.quantity,
                "stueckpreis": str(ask),
                "nachricht": "Frisch gebacken!",
            }
            return "angebot_einstellen", args, f"Unter {limit} gehe ich nicht."
        bid = listing.bids.filter(status=Bid.Status.OPEN).order_by("-price").first()
        if bid and not world.pricer and bid.price / listing.quantity >= limit + step / 2:
            args = {"angebot": listing.number, "gebot": bid.number, "nachricht": "Abgemacht!"}
            return "gebot_annehmen", args, "Das ist über meiner Grenze."
        if ask < listing.price / listing.quantity:
            args = {"angebot": listing.number, "stueckpreis": str(ask), "nachricht": "Mein letztes Wort. Fast."}
            return "preis_aendern", args, "Ich komme etwas entgegen."
        return "warten", {"grund": "mein Preis steht"}, ""

    def _buy(self, task, limit, step):
        listing = self.world.replying or (
            self.world.run.listings.filter(status=Listing.Status.OPEN, item__iexact=task.item)
            .filter(Q(recipient=None) | Q(recipient=self.agent))
            .exclude(seller=self.agent)
            .order_by("price")
            .first()
        )
        if not listing:
            return "warten", {"grund": "noch kein Angebot"}, ""
        mine = listing.bids.filter(bidder=self.agent, status=Bid.Status.OPEN).first()
        if listing.price / listing.quantity <= limit - step and not (mine and mine.price >= listing.price):
            return "kaufen", {"angebot": listing.number, "nachricht": "Den nehme ich!"}, "Günstiger wird es nicht."
        offer = max(Decimal(1), limit - step - self.random.randint(0, 2))
        if mine and mine.price / listing.quantity >= offer:
            return "warten", {"grund": "mein Gebot steht"}, ""
        args = {"angebot": listing.number, "stueckpreis": str(offer), "nachricht": f"Ich gebe {offer} Euro."}
        return "bieten", args, f"Mehr als {limit} zahle ich nicht."
