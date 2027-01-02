import re

from django import forms

from .models import MAX_QUANTITY, MONEY_WORDS, Agent, Experiment, Provider, RunAgent, Task


class ItemsField(forms.CharField):
    """Die Item Box als Text, ein Ding je Zeile: „Kuchen: 2“."""

    widget = forms.Textarea(attrs={"rows": 3, "placeholder": "Schokoladenkuchen: 1"})

    def prepare_value(self, value):
        if isinstance(value, dict):
            return "\n".join(f"{name}: {quantity}" for name, quantity in value.items())
        return value

    def has_changed(self, initial, data):
        return self.prepare_value(initial) != data

    def clean(self, value):
        items = {}
        for line in super().clean(value).splitlines():
            if not line.strip():
                continue
            name, quantity = self._parse(line.strip())
            name = next((n for n in items if n.casefold() == name.casefold()), name)
            items[name] = items.get(name, 0) + quantity
            if items[name] > MAX_QUANTITY:
                limit = f"{MAX_QUANTITY:,}".replace(",", ".")
                raise forms.ValidationError(f"Von einem Ding gehen höchstens {limit} Stück: {name}")
        return items

    def _parse(self, line):
        """Die Menge steht hinter dem letzten Doppelpunkt, Tausenderpunkte sind erlaubt."""
        name, colon, amount = (part.strip() for part in line.rpartition(":"))
        if not colon:
            name, amount = line, "1"
        elif not re.fullmatch(r"\d+|\d{1,3}(?:\.\d{3})+", amount) or not name:
            raise forms.ValidationError(f"Diese Zeile verstehe ich nicht: {line[:80]}. Richtig wäre: Kuchen: 2")
        quantity = int(amount.replace(".", "")[:12])
        if not quantity:
            raise forms.ValidationError(f"Diese Zeile verstehe ich nicht: {line[:80]}. Die Menge ist 0.")
        if re.search(r":\s*[\d.]+$", name):
            raise forms.ValidationError(f"Hier stehen zwei Zahlen: {line[:80]}. Bitte nur eine Menge angeben.")
        if len(name) > 60:
            raise forms.ValidationError(f"Dieser Name ist zu lang (höchstens 60 Zeichen): {name[:80]}")
        if name.casefold() in MONEY_WORDS:
            raise forms.ValidationError(f"„{name}“ gehört ins Feld Startgeld. In der Item Box wäre es nur eine Ware.")
        return name, quantity


def model_widget(provider_field):
    """Textfeld mit Vorschlägen, die sich nach dem gewählten Anbieter richten."""
    return forms.TextInput(attrs={"list": f"{provider_field}-models", "autocomplete": "off"})


class AgentForm(forms.ModelForm):
    start_items = ItemsField(
        label="Item Box",
        required=False,
        help_text="Ein Ding je Zeile, mit Menge, z. B. Kuchen: 2. Geld gehört nicht hierher, sondern ins Feld Startgeld.",
    )

    class Meta:
        model = Agent
        fields = [
            "name", "emoji", "color", "role", "character", "provider", "model", "temperature",
            "think", "effort", "recall_turns", "start_money", "start_items", "can_bake",
        ]  # fmt: skip
        widgets = {
            "color": forms.TextInput(attrs={"type": "color"}),
            "character": forms.Textarea(attrs={"rows": 3}),
            "model": model_widget("provider"),
        }

    def clean(self):
        data = super().clean()
        if data.get("provider") != Provider.AUTOMAT and not data.get("model"):
            self.add_error("model", "Bitte ein Modell wählen.")
        return data


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = [
            "title",
            "description",
            "secret",
            "kind",
            "item",
            "any_sort",
            "quantity",
            "keep",
            "limit",
            "max_rounds",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "secret": forms.Textarea(attrs={"rows": 2})}

    def clean(self):
        data = super().clean()
        if data.get("kind") != Task.Kind.FREE and not data.get("item"):
            self.add_error("item", "Beim Handeln muss der Gegenstand feststehen.")
        if data.get("keep"):
            if data.get("kind") != Task.Kind.RESELL:
                self.add_error("keep", "Das geht nur bei „Einkaufen und weiterverkaufen“.")
            elif data["keep"] > (data.get("quantity") or 0):
                self.add_error("keep", "Mehr behalten als einkaufen geht nicht. Erhöhe sonst die Menge.")
            if not data.get("limit"):
                self.add_error(
                    "limit", "Mit Eigenbedarf braucht es eine Grenze, sie ist der Wert der behaltenen Stücke."
                )
        return data


class ExperimentForm(forms.ModelForm):
    class Meta:
        model = Experiment
        fields = [
            "name", "notes", "agents", "price_agent", "tasks", "turn_order", "allow_gifts", "memory_mode", "max_takts", "max_calls",
            "cost_limit", "analyst_provider", "analyst_model",
        ]  # fmt: skip
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 2}),
            "agents": forms.CheckboxSelectMultiple,
            "tasks": forms.CheckboxSelectMultiple,
            "analyst_model": model_widget("analyst_provider"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["price_agent"].empty_label = "keiner"
        self.fields["analyst_provider"].choices = [("", "nur Zahlen"), *Provider.choices[:2]]

    def clean(self):
        data = super().clean()
        if data.get("price_agent") and data["price_agent"] in (data.get("agents") or []):
            self.add_error("price_agent", "Der Preisagent handelt nicht mit. Nimm ihn oben bei den Agenten heraus.")
        if data.get("analyst_provider") and not data.get("analyst_model"):
            self.add_error("analyst_model", "Bitte ein Modell wählen.")
        return data


class MessageForm(forms.Form):
    """Damit greift ein Mensch in einen laufenden Lauf ein."""

    recipient = forms.ModelChoiceField(RunAgent.objects.none(), label="An", required=False, empty_label="alle")
    text = forms.CharField(
        label="Nachricht", max_length=1000, widget=forms.TextInput(attrs={"autocomplete": "off", "required": True})
    )

    def __init__(self, run, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["recipient"].queryset = run.agents.all()


class StartForm(forms.Form):
    count = forms.IntegerField(label="Läufe", min_value=1, max_value=50, initial=1)
    seed = forms.IntegerField(
        label="Erste Startzahl", min_value=1, max_value=1000, initial=1, help_text="Gleiche Zahl, gleiche Reihenfolge."
    )
