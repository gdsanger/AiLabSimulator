#!/bin/sh
# Startet Oberfläche und Arbeiter zusammen. Beenden mit Strg+C.
cd "$(dirname "$0")" || exit 1
PYTHON=.venv/bin/python
if [ ! -x "$PYTHON" ]; then
    echo "Es fehlt die Umgebung. Bitte zuerst die Einrichtung aus der README.md machen."
    exit 1
fi
"$PYTHON" manage.py migrate --no-input || exit 1
"$PYTHON" manage.py labworker &
WORKER=$!
trap 'kill "$WORKER" 2>/dev/null; wait "$WORKER" 2>/dev/null' EXIT
trap 'exit 0' INT TERM
echo "Labor: http://localhost:${PORT:-8000}"
"$PYTHON" manage.py runserver "127.0.0.1:${PORT:-8000}"
