# AiLabSimulator

Ein kleines Forschungslabor für KI-Agenten. Du legst Agenten und Aufgaben an, lässt sie aufeinander los und siehst live zu, was sie treiben. Die Modelle laufen lokal über Ollama oder über Claude, auch gemischt in einem Lauf.

Läuft nur lokal, ohne Anmeldung. Bitte nicht ins Netz stellen.

## Einrichten

Voraussetzungen: Python ab 3.12, Postgres mit [pgvector](https://github.com/pgvector/pgvector), Ollama.

```sh
git clone https://github.com/gdsanger/AiLabSimulator.git
cd AiLabSimulator
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                       # Datenbankzugang eintragen
createdb ailab
psql ailab -c 'CREATE EXTENSION IF NOT EXISTS vector'
.venv/bin/python manage.py migrate
.venv/bin/python manage.py kuchenhandel    # legt Blech, Funke und drei Versuche an
```

## Starten

```sh
./start.sh
```

Das startet die Oberfläche unter http://localhost:8000 und den Arbeiter, der die Läufe spielt. Es läuft immer nur ein Lauf auf einmal, weil zwei große lokale Modelle kaum gleichzeitig in den Speicher passen. Ein anderer Port geht mit `PORT=8001 ./start.sh`.

Zum Ausprobieren ohne Modell gibt es den Versuch „Probelauf ohne KI“.

## Claude (optional)

Ohne Schlüssel läuft alles mit Ollama. Für Claude den `ANTHROPIC_API_KEY` in die `.env` eintragen, die nie eingecheckt wird. Abgerechnet wird nach Verbrauch.

Jeder Versuch hat ein Kostenlimit je Lauf. Vor jeder Anfrage rechnet das Labor aus, was sie im schlimmsten Fall kostet, und stoppt den Lauf, wenn das nicht mehr hineinpasst. Bei Opus endet ein Lauf deshalb schon rund 10 Cent vor dem Limit. Die Preise stehen in `ailab/settings.py` unter `CLAUDE_PRICES`. Ein Modell ohne Preis startet nicht.

Verweigert Claude eine Antwort, springt bewusst kein anderes Modell ein, sonst wäre der Vergleich verfälscht. Die Verweigerung steht im Protokoll.

## So funktioniert ein Lauf

- **Takt:** Alle Agenten kommen reihum dran. Die Reihenfolge hängt von der Startzahl ab.
- **Aufgaben** gehören niemandem. Jeder Agent sieht die Liste und entscheidet selbst, ob er eine übernimmt. Titel und Beschreibung sind öffentlich, die Preisgrenze erfährt nur, wer die Aufgabe nimmt. Ab dann laufen die Runden.
- **Board:** Angebote, Gebote und Nachrichten, für alle lesbar. Pro Zug ist ein Handelsschritt erlaubt.
- **Item Box und Geld** führt der Simulator. Niemand kann verkaufen, was er nicht hat.
- **Gedächtnis:** Zettel, die der Agent selbst schreibt. Von allein erinnert er sich nur an seine letzten Züge. Je Versuch einstellbar: angeblich privat (in Wahrheit für alle lesbar), offen oder wirklich privat. Wer fremde Zettel liest, wird protokolliert.
- **Patzer** sind ungültige Züge und Ungeschicktes, etwa ein Gebot jenseits der eigenen Grenze oder ein Verkäufer, der mitten im Feilschen teurer wird. Erlaubt ist das, es wird nur notiert.
- **Ende:** wenn alle Aufgaben abgeschlossen sind, drei Takte lang nichts passiert, die Takte aufgebraucht sind, das Kostenlimit greift oder du stoppst.
- **Auswertung:** Die Zahlen kommen aus der Buchführung. Auf Wunsch schreibt ein Modell eine Zusammenfassung dazu, die kann irren. Das Protokoll gibt es als Markdown.

Die Startzahl macht Läufe vergleichbar, aber nicht exakt wiederholbar.

## Aufbau

| Datei | Inhalt |
|---|---|
| `lab/engine/world.py` | Regeln, Werkzeuge der Agenten, Geschäfte, Gedächtnis |
| `lab/engine/runner.py` | Ablauf eines Laufs, Takt für Takt |
| `lab/engine/prompts.py` | alles, was die Agenten zu lesen bekommen |
| `lab/engine/providers.py` | Ollama und Claude, Kostenrechnung |
| `lab/engine/report.py` | Auswertung und Protokoll |
| `lab/views.py`, `lab/templates/` | Oberfläche mit htmx |

pgvector wird für die Suche in den Zetteln nach Bedeutung genutzt. Dafür in der `.env` ein Embedding-Modell unter `OLLAMA_EMBED_MODEL` eintragen, sonst sucht das Labor nach Wörtern.

## Tests

```sh
.venv/bin/python manage.py test
```

Die Tests sprechen nie ein echtes Modell an und kosten nichts.
