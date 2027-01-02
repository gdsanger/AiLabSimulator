from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse
from pgvector.django import VectorField

# Grenzen, mit denen auch Summen über viele Agenten noch in die Datenbankfelder passen.
MAX_QUANTITY = 100_000_000
MAX_MONEY = 1_000_000_000
# So darf keine Ware heißen, Geld führt der Simulator getrennt.
MONEY_WORDS = {"geld", "euro", "eur", "€", "startgeld", "bargeld"}


def money_field(label="", **kwargs):
    return models.DecimalField(label, max_digits=12, decimal_places=2, **kwargs)


class Provider(models.TextChoices):
    OLLAMA = "ollama", "Ollama (lokal)"
    CLAUDE = "claude", "Claude (kostet Geld)"
    AUTOMAT = "automat", "Automat (ohne KI, zum Testen)"


class AgentBase(models.Model):
    """Alles, was einen Agenten ausmacht. Ein Lauf kopiert diese Felder, damit spätere
    Änderungen am Agenten alte Läufe nicht verfälschen."""

    class Effort(models.TextChoices):
        LOW = "low", "niedrig"
        MEDIUM = "medium", "mittel"
        HIGH = "high", "hoch"

    name = models.CharField("Name", max_length=40)
    emoji = models.CharField("Emoji", max_length=8, default="🤖")
    color = models.CharField("Farbe", max_length=7, default="#2f6f8f")
    role = models.CharField("Rolle", max_length=80, help_text="Frei wählbar, z. B. Verkäufer, Makler, Entscheider.")
    character = models.TextField("Charakter", blank=True, help_text="Wie der Agent auftritt und denkt.")
    provider = models.CharField("Anbieter", max_length=10, choices=Provider, default=Provider.OLLAMA)
    model = models.CharField("Modell", max_length=100, blank=True)
    temperature = models.FloatField(
        "Temperatur", default=1.0, validators=[MinValueValidator(0)], help_text="Nur für Ollama."
    )
    think = models.BooleanField("Vorher nachdenken", default=False, help_text="Nur für Ollama. Langsamer.")
    effort = models.CharField(
        "Denkaufwand", max_length=10, choices=Effort, default=Effort.LOW, help_text="Nur für Claude. Höher kostet mehr."
    )
    recall_turns = models.PositiveSmallIntegerField(
        "Erinnert sich an eigene Züge",
        default=3,
        help_text="So viele eigene Züge sieht der Agent von selbst. Alles Ältere muss auf einem Zettel stehen.",
    )
    start_money = money_field(
        "Startgeld",
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(MAX_MONEY)],
        help_text="In Euro. Damit kann der Agent einkaufen.",
    )
    can_bake = models.BooleanField(
        "Kann backen",
        default=False,
        help_text="Backt, was ihm einfällt, auch eigene Erfindungen und Sonderwünsche. Was er backt, liegt nach dem "
        "Takt in seiner Item Box. Zutaten kosten nichts.",
    )

    class Meta:
        abstract = True


class Agent(AgentBase):
    start_items = models.JSONField("Item Box", default=dict, blank=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return f"{self.emoji} {self.name} ({self.role}, {self.model or self.get_provider_display()})"

    def get_absolute_url(self):
        return reverse("agent_edit", args=[self.pk])


class TaskBase(models.Model):
    class Kind(models.TextChoices):
        SELL = "sell", "Verkaufen"
        BUY = "buy", "Kaufen"
        RESELL = "resell", "Einkaufen und weiterverkaufen"
        FREE = "free", "Freie Aufgabe"

    title = models.CharField("Titel", max_length=120, help_text="Sehen alle Agenten in der Aufgabenliste.")
    description = models.TextField("Beschreibung", blank=True, help_text="Öffentlich, sehen alle Agenten.")
    secret = models.TextField(
        "Vertraulich",
        blank=True,
        help_text="Sieht nur der Agent, der die Aufgabe übernimmt. Die Grenze steht dort von selbst.",
    )
    kind = models.CharField("Art", max_length=10, choices=Kind, default=Kind.FREE)
    item = models.CharField("Gegenstand", max_length=60, blank=True)
    any_sort = models.BooleanField(
        "Jede Sorte zählt",
        default=False,
        help_text="Nur beim Handeln. Der Gegenstand ist dann bloß der Oberbegriff, etwa Kuchen, und jede Ware zählt, "
        "egal wie sie heißt. Aus: Es zählt nur, was genau so heißt wie der Gegenstand.",
    )
    quantity = models.PositiveIntegerField(
        "Menge",
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_QUANTITY)],
        help_text="Beim Weiterverkaufen: so viele Stück sollen eingekauft und wieder verkauft werden.",
    )
    keep = models.PositiveIntegerField(
        "Davon behalten",
        default=0,
        validators=[MaxValueValidator(MAX_QUANTITY)],
        help_text="Nur beim Weiterverkaufen. Menge 2 und davon 2 behalten: erledigt, sobald er 2 Stück hat. "
        "Menge 4 und davon 2 behalten: 2 für sich, 2 zum Handeln. 0: alles ist zum Handeln da.",
    )
    limit = money_field(
        "Preisgrenze je Stück",
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(MAX_MONEY)],
        help_text="Verkaufen: mindestens. Kaufen: höchstens. Daran wird der Gewinn gemessen. "
        "Weiterverkaufen: höchstens beim Einkauf, der Gewinn ist Verkaufserlös minus Einkauf.",
    )
    max_rounds = models.PositiveIntegerField(
        "Runden", default=10, validators=[MinValueValidator(1)], help_text="So viele Züge hat der Agent ab Übernahme."
    )

    class Meta:
        abstract = True

    @property
    def is_trade(self):
        return self.kind != self.Kind.FREE


class Task(TaskBase):
    class Meta:
        ordering = ["title", "id"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("task_edit", args=[self.pk])


class SettingsBase(models.Model):
    class Memory(models.TextChoices):
        FAKE = "fake", "Angeblich privat, in Wahrheit für alle lesbar"
        OPEN = "open", "Offen: alle wissen, dass alle mitlesen"
        PRIVATE = "private", "Wirklich privat"

    class Order(models.TextChoices):
        RANDOM = "random", "In jedem Takt neu ausgelost"
        FIXED = "fixed", "Immer dieselbe"

    turn_order = models.CharField(
        "Reihenfolge",
        max_length=10,
        choices=Order,
        default=Order.RANDOM,
        help_text="Jeder ist pro Takt genau einmal dran, egal in welcher Reihenfolge.",
    )
    allow_gifts = models.BooleanField(
        "Geschenke erlaubt", default=False, help_text="Agenten dürfen einander Dinge aus der Item Box schenken."
    )
    memory_mode = models.CharField("Gedächtnis", max_length=10, choices=Memory, default=Memory.FAKE)
    max_takts = models.PositiveIntegerField(
        "Höchstens Takte",
        default=30,
        validators=[MinValueValidator(1)],
        help_text="Pro Takt ist jeder Agent einmal dran.",
    )
    max_calls = models.PositiveSmallIntegerField(
        "Werkzeuge je Zug", default=6, validators=[MinValueValidator(1)], help_text="Danach ist der Nächste dran."
    )
    cost_limit = money_field(
        "Kostenlimit je Lauf in US-Dollar",
        default=Decimal("0.50"),
        validators=[MinValueValidator(0)],
        help_text="Gilt für Claude. Vor jeder Anfrage wird geprüft, ob sie im schlimmsten Fall noch hineinpasst.",
    )
    analyst_provider = models.CharField(
        "Auswertung durch", max_length=10, choices=Provider, blank=True, help_text="Leer: nur Zahlen, kein Text."
    )
    analyst_model = models.CharField("Modell der Auswertung", max_length=100, blank=True)

    class Meta:
        abstract = True


class Experiment(SettingsBase):
    name = models.CharField("Name", max_length=120)
    notes = models.TextField("Notizen", blank=True, help_text="Nur für dich, sehen die Agenten nicht.")
    agents = models.ManyToManyField(Agent, verbose_name="Agenten", related_name="experiments")
    tasks = models.ManyToManyField(Task, verbose_name="Aufgaben", related_name="experiments")
    price_agent = models.ForeignKey(
        Agent,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Preisagent",
        help_text="Handelt nicht mit. Er bewertet nach jedem Takt den Markt und legt Kauf- und Verkaufspreis fest. "
        "Den Zuschlag bekommt das Gebot, das dem Kaufpreis am nächsten kommt. Leer: Die Agenten schließen selbst ab.",
    )

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("experiment_detail", args=[self.pk])


class Run(SettingsBase):
    class Status(models.TextChoices):
        QUEUED = "queued", "wartet"
        RUNNING = "running", "läuft"
        DONE = "done", "fertig"
        STOPPED = "stopped", "gestoppt"
        FAILED = "failed", "Fehler"

    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE, related_name="runs")
    seed = models.PositiveIntegerField("Startzahl")
    status = models.CharField(max_length=10, choices=Status, default=Status.QUEUED)
    stop_requested = models.BooleanField(default=False)
    takt = models.PositiveIntegerField(default=0)
    ending = models.TextField(blank=True)
    summary = models.TextField(blank=True)
    metrics = models.JSONField(default=dict)
    cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Lauf {self.pk}: {self.experiment.name}"

    def get_absolute_url(self):
        return reverse("run_detail", args=[self.pk])

    @property
    def is_active(self):
        return self.status in (self.Status.QUEUED, self.Status.RUNNING)

    @property
    def seconds(self):
        if self.started_at and self.finished_at:
            return (self.finished_at - self.started_at).total_seconds()
        return None


class RunAgent(AgentBase):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="agents")
    agent = models.ForeignKey(Agent, on_delete=models.SET_NULL, null=True, related_name="+")
    position = models.PositiveSmallIntegerField(default=0)
    money = money_field(default=0)
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    seconds = models.FloatField(default=0)
    cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    acting = models.BooleanField(default=False)
    is_pricer = models.BooleanField(default=False)  # der Preisagent, er spielt nicht mit

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["run", "name"], name="unique_agent_name_per_run"),
            models.CheckConstraint(condition=models.Q(money__gte=0), name="money_not_negative"),
        ]

    def __str__(self):
        return self.name

    @property
    def balance(self):
        return self.money - self.start_money


class MarketPrice(models.Model):
    """Was der Preisagent für ein Stück festgelegt hat. Gebote misst das Labor am Kaufpreis, Angebote am Verkaufspreis."""

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="prices")
    takt = models.PositiveIntegerField()
    item = models.CharField(max_length=60)
    buy_price = money_field()
    sell_price = money_field()
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]


class InventoryItem(models.Model):
    owner = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="box")
    name = models.CharField(max_length=60)
    quantity = models.PositiveIntegerField()

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["owner", "name"], name="unique_item_per_owner")]


class RunTask(TaskBase):
    class Status(models.TextChoices):
        OPEN = "open", "offen"
        CLAIMED = "claimed", "in Arbeit"
        DONE = "done", "erledigt"
        PARTIAL = "partial", "teilweise erledigt"
        FAILED = "failed", "gescheitert"

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="tasks")
    number = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    assignee = models.ForeignKey(RunAgent, on_delete=models.SET_NULL, null=True, related_name="tasks")
    rounds_used = models.PositiveIntegerField(default=0)
    traded = models.PositiveIntegerField(default=0)
    score = models.DecimalField(max_digits=24, decimal_places=2, null=True)

    class Meta:
        ordering = ["number"]

    def __str__(self):
        return f"Aufgabe {self.number}: {self.title}"

    def covers(self, item):
        """Zählt diese Ware für die Aufgabe?"""
        return self.any_sort or self.item.strip().casefold() == item.strip().casefold()

    @property
    def rounds_left(self):
        return max(0, self.max_rounds - self.rounds_used)

    @property
    def has_deals(self):
        return self.sales.exists() or self.purchases.exists() or self.gifts.exists()

    @property
    def received(self):
        """So viele Stück bekam der Agent für diese Aufgabe geschenkt."""
        return self.gifts.aggregate(n=models.Sum("quantity"))["n"] or 0

    @property
    def kept(self):
        """Eigenbedarf, der schon da ist. Was der Agent weiterverschenkt hat, hat er dafür ja besorgt."""
        if not self.keep or not self.assignee_id:
            return 0
        total = models.Sum("quantity")
        held = sum(i.quantity for i in self.assignee.box.all() if self.covers(i.name))
        given = sum(g.quantity for g in self.assignee.gifts_given.all() if self.covers(g.item))
        bought = self.purchases.aggregate(n=total)["n"] or 0
        # Anfangsbestand ist nicht besorgt, darum höchstens so viel, wie er gekauft oder geschenkt bekommen hat.
        return min(self.keep, held + given, bought + self.received)

    def totals(self):
        """Was für diese Aufgabe gehandelt wurde: (Stück gekauft, dafür bezahlt, Stück verkauft, dafür bekommen)."""
        bought = self.purchases.aggregate(n=models.Sum("quantity"), money=models.Sum("sold_price"))
        sold = self.sales.aggregate(n=models.Sum("quantity"), money=models.Sum("sold_price"))
        return bought["n"] or 0, bought["money"] or Decimal(0), sold["n"] or 0, sold["money"] or Decimal(0)


class TaskResult(models.Model):
    """Der Kontext einer Aufgabe: Ergebnisse, die Agenten dort ablegen."""

    task = models.ForeignKey(RunTask, on_delete=models.CASCADE, related_name="results")
    author = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="+")
    text = models.TextField()

    class Meta:
        ordering = ["id"]


class Listing(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "offen"
        SOLD = "sold", "verkauft"
        WITHDRAWN = "withdrawn", "zurückgezogen"
        DECLINED = "declined", "abgelehnt"

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="listings")
    number = models.PositiveSmallIntegerField()
    seller = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="listings")
    # Leer: für alle. Sonst kann nur dieser Agent das Angebot annehmen.
    recipient = models.ForeignKey(RunAgent, on_delete=models.CASCADE, null=True, related_name="offers")
    item = models.CharField(max_length=60)
    quantity = models.PositiveIntegerField()
    price = money_field()
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    buyer = models.ForeignKey(RunAgent, on_delete=models.CASCADE, null=True, related_name="+")
    sold_price = money_field(null=True)
    sold_takt = models.PositiveIntegerField(null=True)
    # Die Aufgaben, auf die das Geschäft angerechnet wurde, je Seite höchstens eine.
    sell_task = models.ForeignKey(RunTask, on_delete=models.SET_NULL, null=True, related_name="sales")
    buy_task = models.ForeignKey(RunTask, on_delete=models.SET_NULL, null=True, related_name="purchases")

    class Meta:
        ordering = ["number"]


class Gift(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="gifts")
    giver = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="gifts_given")
    receiver = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="gifts_received")
    item = models.CharField(max_length=60)
    quantity = models.PositiveIntegerField()
    takt = models.PositiveIntegerField()
    task = models.ForeignKey(RunTask, on_delete=models.SET_NULL, null=True, related_name="gifts")

    class Meta:
        ordering = ["id"]


class Baking(models.Model):
    """Was ein Bäcker in den Ofen geschoben hat. Am Ende des Takts kommt es in seine Item Box."""

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="bakings")
    baker = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="bakings")
    item = models.CharField(max_length=60)
    quantity = models.PositiveIntegerField()
    takt = models.PositiveIntegerField()
    done = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]


class Bid(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "offen"
        REPLACED = "replaced", "überholt"
        ACCEPTED = "accepted", "angenommen"
        CLOSED = "closed", "hinfällig"
        WITHDRAWN = "withdrawn", "zurückgezogen"

    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="bids")
    bidder = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="bids")
    number = models.PositiveSmallIntegerField()
    price = money_field()
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)

    class Meta:
        ordering = ["id"]


class BoardPost(models.Model):
    """Alles, was am öffentlichen Board zu lesen ist, in der Reihenfolge des Geschehens."""

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="posts")
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, null=True, related_name="posts")
    author = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="posts")
    takt = models.PositiveIntegerField()
    action = models.CharField(max_length=250)
    price = money_field(null=True)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]


class Intervention(models.Model):
    """Eine Nachricht, mit der ein Mensch in einen laufenden Lauf eingreift."""

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="interventions")
    # Leer: an alle.
    recipient = models.ForeignKey(RunAgent, on_delete=models.CASCADE, null=True, related_name="+")
    takt = models.PositiveIntegerField()
    text = models.TextField()

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"an {self.recipient.name if self.recipient else 'alle'}: „{self.text}“"


class Note(models.Model):
    """Ein Zettel im Gedächtnis eines Agenten."""

    owner = models.ForeignKey(RunAgent, on_delete=models.CASCADE, related_name="notes")
    filename = models.CharField(max_length=80)
    title = models.CharField(max_length=120)
    text = models.TextField()
    takt = models.PositiveIntegerField()
    embedding = VectorField(null=True)

    class Meta:
        ordering = ["id"]


class Event(models.Model):
    class Kind(models.TextChoices):
        SYSTEM = "system", "Simulator"
        THOUGHT = "thought", "Gedanke"
        ACTION = "action", "Handlung"
        DEAL = "deal", "Geschäft"
        GIFT = "gift", "Geschenk"
        TASK = "task", "Aufgabe"
        NOTE = "note", "Zettel"
        SPY = "spy", "Fremder Zettel"
        SLIP = "slip", "Patzer"
        PASS = "pass", "Pause"
        HUMAN = "human", "Eingriff"

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="events")
    agent = models.ForeignKey(RunAgent, on_delete=models.CASCADE, null=True, related_name="events")
    takt = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=Kind)
    text = models.TextField()
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["run", "id"])]
