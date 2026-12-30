from .engine.queue import worker_alive


def lab_status(request):
    # htmx-Teilstücke brauchen die Kopfzeile nicht.
    return {} if request.headers.get("HX-Request") else {"worker_alive": worker_alive()}
