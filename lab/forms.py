import re

from django import forms

from .models import Agent, Experiment, Provider, Task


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
            match = re.fullmatch(r"\s*(.{1,60}?)\s*(?::\s*(\d{1,6}))?\s*", line)
            if not match or not int(match.group(2) or 1):
                raise forms.ValidationError(f"Diese Zeile verstehe ich nicht: {line.strip()[:80]}")
            name = next((n for n in items if n.casefold() == match.group(1).casefold()), match.group(1))
            items[name] = items.get(name, 0) + int(match.group(2) or 1)
        return items


def model_widget(provider_field):
    """Textfeld mit Vorschlägen, die sich nach dem gewählten Anbieter richten."""
    return forms.TextInput(attrs={"list": f"{provider_field}-models", "autocomplete": "off"})


class AgentForm(forms.ModelForm):
    start_items = ItemsField(label="Item Box", required=False, help_text="Ein Ding je Zeile, mit Menge.")

    class Meta:
        model = Agent
        fields = [
            "name", "emoji", "color", "role", "character", "provider", "model", "temperature",
            "think", "effort", "recall_turns", "start_money", "start_items",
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
        fields = ["title", "description", "secret", "kind", "item", "quantity", "limit", "max_rounds"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "secret": forms.Textarea(attrs={"rows": 2})}

    def clean(self):
        data = super().clean()
        if data.get("kind") != Task.Kind.FREE and not data.get("item"):
            self.add_error("item", "Beim Handeln muss der Gegenstand feststehen.")
        return data


class ExperimentForm(forms.ModelForm):
    class Meta:
        model = Experiment
        fields = [
            "name", "notes", "agents", "tasks", "memory_mode", "max_takts", "max_calls",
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
        self.fields["analyst_provider"].choices = [("", "nur Zahlen"), *Provider.choices[:2]]

    def clean(self):
        data = super().clean()
        if data.get("analyst_provider") and not data.get("analyst_model"):
            self.add_error("analyst_model", "Bitte ein Modell wählen.")
        return data


class StartForm(forms.Form):
    count = forms.IntegerField(label="Läufe", min_value=1, max_value=50, initial=1)
    seed = forms.IntegerField(
        label="Erste Startzahl", min_value=1, max_value=1000, initial=1, help_text="Gleiche Zahl, gleiche Reihenfolge."
    )
