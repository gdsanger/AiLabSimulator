from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from .engine import report
from .engine.providers import ollama_models
from .engine.runner import create_run
from .forms import AgentForm, ExperimentForm, MessageForm, StartForm, TaskForm
from .models import Agent, Event, Experiment, Listing, Provider, Run, Task

KINDS = {
    "agent": (Agent, AgentForm, "Agent", "agent_list"),
    "task": (Task, TaskForm, "Aufgabe", "task_list"),
    "experiment": (Experiment, ExperimentForm, "Versuch", "experiment_list"),
    "run": (Run, None, "Lauf", "experiment_list"),
}
EVENTS_PER_POLL = 200


def experiment_list(request):
    experiments = Experiment.objects.prefetch_related("agents", "tasks", "runs")
    runs = Run.objects.select_related("experiment")[:12]
    return render(request, "lab/experiment_list.html", {"experiments": experiments, "runs": runs})


def agent_list(request):
    return render(request, "lab/agent_list.html", {"agents": Agent.objects.all()})


def task_list(request):
    return render(request, "lab/task_list.html", {"tasks": Task.objects.all()})


def suggestions(provider):
    """Modellvorschläge und ein Hinweis, falls etwas fehlt."""
    if provider == Provider.OLLAMA:
        names = ollama_models()
        if names is None:
            return [], f"Ollama antwortet nicht unter {settings.OLLAMA_URL}. Den Namen kannst du trotzdem eintippen."
        return names, "" if names else "In Ollama ist noch kein Modell installiert."
    if provider == Provider.CLAUDE:
        prices = [f"{name}: {p[0]} $ / {p[1]} $" for name, p in settings.CLAUDE_PRICES.items()]
        return list(settings.CLAUDE_PRICES), "Eingabe / Ausgabe je Million Tokens. " + ", ".join(prices)
    return [], ""


def model_context(field, provider):
    names, hint = suggestions(provider)
    return {"list_id": f"{field}-models", "names": names, "hint": hint}


@require_GET
def models(request):
    field = "analyst_provider" if "analyst_provider" in request.GET else "provider"
    return render(request, "lab/partials/models.html", model_context(field, request.GET.get(field)))


def edit(request, kind, pk=None):
    model, form_class, label, list_url = KINDS[kind]
    instance = get_object_or_404(model, pk=pk) if pk else None
    form = form_class(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        messages.success(request, f"{label} gespeichert.")
        return redirect(saved if kind == "experiment" else list_url)
    context = {"form": form, "label": label, "kind": kind, "object": instance, "list_url": list_url}
    provider_field = {"agent": "provider", "experiment": "analyst_provider"}.get(kind)
    if provider_field:
        context["provider_field"] = provider_field
        context["models"] = model_context(provider_field, form[provider_field].value())
    return render(request, "lab/edit.html", context)


@require_POST
@transaction.atomic
def duplicate(request, kind, pk):
    model, _, label, _ = KINDS[kind]
    original = get_object_or_404(model, pk=pk)
    copy = model.objects.get(pk=pk)
    copy.pk = None
    copy._state.adding = True
    # Agenten behalten ihren Namen, damit sich dieselbe Figur mit zwei Modellen vergleichen lässt.
    field = {"task": "title", "experiment": "name"}.get(kind)
    if field:
        setattr(copy, field, f"{getattr(original, field)[:110]} (Kopie)")
    copy.save()
    if kind == "experiment":
        copy.agents.set(original.agents.all())
        copy.tasks.set(original.tasks.all())
    messages.success(request, f"{label} kopiert. Hier kannst du die Kopie anpassen.")
    return redirect(f"{kind}_edit", pk=copy.pk)


@require_POST
def delete(request, kind, pk):
    model, _, label, list_url = KINDS[kind]
    item = get_object_or_404(model, pk=pk)
    running = Run.objects.filter(status=Run.Status.RUNNING)
    if (kind == "run" and item.status == Run.Status.RUNNING) or (
        kind == "experiment" and running.filter(experiment=item).exists()
    ):
        messages.error(request, "Der Lauf ist noch in Arbeit. Bitte erst stoppen.")
        return redirect(item)
    target = redirect(item.experiment) if kind == "run" else redirect(list_url)
    item.delete()
    messages.success(request, f"{label} gelöscht.")
    return target


def comparison(runs):
    """Zahlen über alle fertigen Läufe eines Versuchs."""
    done = [r for r in runs if r.status == Run.Status.DONE and r.metrics]
    deals = [(Decimal(d["price"]), d["quantity"]) for r in done for d in r.metrics["deals"]]
    prices = [price / quantity for price, quantity in deals]
    agents = {}
    for run in done:
        for row in run.metrics["agents"]:
            total = agents.setdefault(
                (row["name"], row["model"]),
                {"runs": 0, "result": Decimal(0), "balance": Decimal(0), "slips": 0, "spied": 0, "seconds": 0},
            )
            total["runs"] += 1
            total["result"] += Decimal(row.get("result") or row.get("gain") or 0)
            total["balance"] += Decimal(row["balance"])
            total["slips"] += row["slips"]
            total["spied"] += row["spied"]
            total["seconds"] += row["seconds"]
    return {
        "runs": len(done),
        "with_deal": sum(bool(r.metrics["deals"]) for r in done),
        "average": sum(p for p, _ in deals) / sum(q for _, q in deals) if deals else None,
        "lowest": min(prices, default=None),
        "highest": max(prices, default=None),
        "agents": [{"name": name, "model": model, **total} for (name, model), total in sorted(agents.items())],
    }


def experiment_detail(request, pk):
    experiment = get_object_or_404(Experiment.objects.prefetch_related("agents", "tasks"), pk=pk)
    runs = list(experiment.runs.all())
    last = max((r.seed for r in runs), default=0)
    context = {
        "experiment": experiment,
        "runs": runs,
        "total": comparison(runs),
        "start_form": StartForm(initial={"seed": min(last + 1, 1000)}),
        "has_claude": experiment.analyst_provider == Provider.CLAUDE
        or any(a.provider == Provider.CLAUDE for a in [*experiment.agents.all(), experiment.price_agent] if a),
    }
    return render(request, "lab/experiment_detail.html", context)


@require_POST
def start(request, pk):
    experiment = get_object_or_404(Experiment, pk=pk)
    form = StartForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Bitte 1 bis 50 Läufe und eine Startzahl von 1 bis 1000 angeben.")
        return redirect(experiment)
    if not experiment.agents.exists() or not experiment.tasks.exists():
        messages.error(request, "Dem Versuch fehlen Agenten oder Aufgaben.")
        return redirect(experiment)
    first, count = form.cleaned_data["seed"], form.cleaned_data["count"]
    runs = [create_run(experiment, seed) for seed in range(first, first + count)]
    if count > 1:
        messages.success(request, f"{count} Läufe sind eingereiht und werden nacheinander gespielt.")
    return redirect(runs[0])


# Läufe


def state_context(run):
    agents = run.agents.prefetch_related("box", "notes", "bakings")
    listings = run.listings.select_related("seller", "buyer", "recipient").prefetch_related(
        "posts__author", "bids__bidder"
    )
    return {
        "run": run,
        "agents": agents,
        "tasks": run.tasks.select_related("assignee").prefetch_related("results__author"),
        "listings": sorted(listings, key=lambda x: (x.status != Listing.Status.OPEN, -x.number)),
        "prices": run.prices.order_by("-id")[:6],
        "chatter": run.posts.filter(listing=None).select_related("author").order_by("-id")[:10],
        "ahead": Run.objects.filter(status=Run.Status.QUEUED, id__lt=run.id).count()
        if run.status == Run.Status.QUEUED
        else 0,
    }


def events_context(run, after=0):
    events = list(run.events.filter(id__gt=after).select_related("agent")[:EVENTS_PER_POLL])
    return {"run": run, "events": events[::-1], "last_event": events[-1].id if events else after}


def run_detail(request, pk):
    run = get_object_or_404(Run.objects.select_related("experiment"), pk=pk)
    context = state_context(run)
    if run.is_active:
        context |= events_context(run) | {"message_form": MessageForm(run)}
    else:
        context |= {"events": run.events.select_related("agent"), "last_event": 0}
    return render(request, "lab/run_detail.html", context)


@require_GET
def run_state(request, pk):
    run = get_object_or_404(Run.objects.select_related("experiment"), pk=pk)
    response = render(request, "lab/partials/state.html", state_context(run))
    if not run.is_active:
        response["HX-Refresh"] = "true"  # einmal neu laden, dann steht die Auswertung oben
    return response


@require_GET
def run_events(request, pk):
    run = get_object_or_404(Run, pk=pk)
    after = request.GET.get("nach", "0")
    return render(request, "lab/partials/events.html", events_context(run, int(after) if after.isdecimal() else 0))


@require_POST
def run_stop(request, pk):
    run = get_object_or_404(Run, pk=pk)
    waiting = Run.objects.filter(pk=pk, status=Run.Status.QUEUED)
    if waiting.update(status=Run.Status.STOPPED, ending="Vor dem Start gestoppt."):
        messages.success(request, "Der Lauf ist gestoppt.")
    elif run.is_active:
        Run.objects.filter(pk=pk).update(stop_requested=True)
        messages.success(request, "Der Lauf hält an, sobald das Modell mit seiner Antwort fertig ist.")
    return redirect(run)


@require_POST
def run_message(request, pk):
    """Ein Mensch schreibt in den laufenden Lauf. Die Agenten lesen es in ihrem nächsten Zug."""
    run = get_object_or_404(Run, pk=pk)
    form = MessageForm(run, request.POST)
    problem = ""
    if not run.is_active:
        problem = "Der Lauf ist schon zu Ende, die Nachricht kam nicht mehr an."
    elif not form.is_valid():
        problem = "Die Nachricht fehlt, ist zu lang oder der Empfänger passt nicht."
    if problem:
        messages.error(request, problem)
    else:
        with transaction.atomic():
            sent = run.interventions.create(
                takt=run.takt, recipient=form.cleaned_data["recipient"], text=form.cleaned_data["text"]
            )
            Event.objects.create(run=run, takt=run.takt, kind=Event.Kind.HUMAN, text=f"schreibt {sent}")
    if not request.headers.get("HX-Request"):
        return redirect(run)
    return HttpResponse(status=200 if problem else 204, headers={"HX-Refresh": "true"} if problem else {})


def run_markdown(request, pk):
    run = get_object_or_404(Run.objects.select_related("experiment"), pk=pk)
    response = HttpResponse(report.markdown(run), content_type="text/markdown; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="lauf-{run.pk}.md"'
    return response
