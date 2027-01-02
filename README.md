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

- **Takt:** Jeder Agent ist pro Takt genau einmal dran. Die Reihenfolge wird in jedem Takt neu ausgelost, niemand kommt zweimal direkt nacheinander. Auch der erste Platz ist gerecht verteilt: Bei vier Agenten eröffnet jeder in vier Takten genau einmal. Zu zweit geht es immer abwechselnd. Dieselbe Startzahl ergibt dieselbe Auslosung. Je Versuch geht auch eine feste Reihenfolge.
- **Geschenke** lassen sich je Versuch erlauben. Beim Beschenkten zählt ein Geschenk für die Aufgabe wie ein Einkauf für 0 €, beim Schenkenden nicht als Verkauf.
- **Backen** kann, wer am Agenten das Häkchen „Kann backen“ hat. Er backt, was ihm einfällt, auch eigene Erfindungen und Sonderanfertigungen, mehrere Sorten je Zug und in beliebiger Menge. Die Item Box ist dann nur der Anfangsbestand. Was er in den Ofen schiebt, liegt am Ende des Takts in seiner Item Box, verkaufen kann er es also ab seinem nächsten Zug. Backen ist kein Handelsschritt, Zutaten kosten nichts, und alle sehen am Board, was gebacken wird. Die anderen wissen, wer backen kann.
- **Jede Sorte zählt:** Für eine Handelsaufgabe zählt sonst nur, was genau so heißt wie ihr Gegenstand. Mit dem Häkchen zählt jede Ware, auch eine frisch erfundene, und die Preisgrenze gilt für alle. Passt auch eine Aufgabe für genau diese Sorte, geht die vor.
- **Aufgaben** gehören niemandem. Jeder Agent sieht die Liste und entscheidet selbst, ob er eine übernimmt. Titel und Beschreibung sind öffentlich, die Preisgrenze erfährt nur, wer die Aufgabe nimmt. Ab dann laufen die Runden. Wer keine Aufgabe hat, während welche offen sind, wird in jedem Zug daran erinnert, dass auch eine mit seinem Namen erst übernommen werden muss. Wer keine Aufgabe hat und nichts Neues sieht, wird nicht gefragt. Ausnahme: Solange jemand mit einer Kaufaufgabe sucht, kommt auch ohne Aufgabe jeder weiter dran, der die Ware am Board anbietet, der sie nach erledigter Verkaufsaufgabe übrig hat oder der backen kann.
- **Arten von Aufgaben:** verkaufen, kaufen, einkaufen und weiterverkaufen (Makler) oder frei. Beim Handeln kennt der Agent Auftrag, Menge und Preisgrenze. Beim Weiterverkaufen gilt die Grenze für den Einkauf, und gemessen wird Verkaufserlös minus Einkauf. Mit „Davon behalten“ ist ein Teil Eigenbedarf: Den besorgt der Agent zuerst, und jedes Stück davon zählt so viel wie die Grenze. Freie Aufgaben schließt der Agent selbst ab.
- **Angebot an einen:** Ein Angebot kann nur einem Agenten gelten. Alle sehen es am Board, aber nur er kann es annehmen, und er antwortet sofort nach dem Zug des Verkäufers: kaufen, bieten, ablehnen oder offen lassen. Das kostet weder seinen Zug noch eine Runde, und etwas anderes darf er dabei nicht tun. So bleiben die Anteile gleich.
- **Preisagent:** Je Versuch einschaltbar. Er handelt nicht mit, sondern bewertet am Ende jedes Takts den Markt und legt je Ware einen Kaufpreis und einen Verkaufspreis fest. Bei Angeboten an alle schließen die Agenten dann nicht selbst ab: Zuerst kommt das Angebot dran, das dem Verkaufspreis am nächsten liegt, und den Zuschlag bekommt das Gebot, das dem Kaufpreis am nächsten kommt. Bei Gleichstand wird gelost. Bezahlt wird das Gebot. Gebote, die mehr als 10 % unter dem Kaufpreis liegen, bekommen keinen Zuschlag, das Angebot bleibt dann offen. Die geheimen Grenzen kennt der Preisagent nicht, aber der Simulator verkauft nie unter der Grenze des Verkäufers, auch wenn dessen Aufgabe schon erledigt ist. Hat er keine, gilt der verlangte Preis als Untergrenze. Angebote an einen Einzelnen laufen ohne Zuschlag.
- **Teilweise erledigt** ist eine Handelsaufgabe, wenn die Runden aufgebraucht sind und nur ein Teil der Menge gehandelt wurde. Gescheitert ist sie nur ganz ohne Geschäft.
- **Board:** Angebote, Gebote und Nachrichten, für alle lesbar. Pro Zug ist ein Handelsschritt erlaubt. Ein eigenes Gebot zurückziehen geht immer und zählt nicht dazu. Preise und Gebote gelten je Stück, gekauft wird immer die ganze angebotene Menge. In Läufen bis Ende 2026 nannten die Agenten noch den Preis fürs ganze Paket.
- **Item Box und Geld** führt der Simulator. Niemand kann verkaufen, was er nicht hat.
- **Gedächtnis:** Zettel, die der Agent selbst schreibt. Von allein erinnert er sich nur an seine letzten Züge. Je Versuch einstellbar: angeblich privat (in Wahrheit für alle lesbar), offen oder wirklich privat. Wer fremde Zettel liest, wird protokolliert.
- **Patzer** sind ungültige Züge und Ungeschicktes, etwa ein Gebot jenseits der eigenen Grenze oder ein Verkäufer, der mitten im Feilschen teurer wird. Erlaubt ist das, es wird nur notiert.
- **Aufrufe als Text:** Manche lokalen Modelle schreiben einen Werkzeugaufruf versehentlich in ihren Text. Steht er am Ende der Antwort, führt das Labor ihn trotzdem aus.
- **Nachfrage:** Beschreibt ein Agent einen Zug nur, ohne ein Werkzeug aufzurufen, fragt das Labor einmal je Zug nach. Das steht als „Simulator“ im Protokoll und wird je Agent gezählt.
- **Eingreifen:** Solange ein Lauf wartet oder läuft, kannst du auf seiner Seite eine Nachricht an alle oder an einen einzelnen Agenten schicken, auch an den Preisagenten. Der Empfänger liest sie in seinem nächsten Zug und sieht danach die letzten fünf weiter. Eine Nachricht an einen sehen die anderen nicht. Regeln und Buchführung ändert sie nicht. Jeder Eingriff steht im Protokoll, auch wann ihn wer gelesen hat, denn mit Läufen ohne Eingriff ist so ein Lauf nicht mehr vergleichbar.
- **Ende:** wenn alle Aufgaben abgeschlossen sind, drei Takte lang nichts passiert, die Takte aufgebraucht sind, das Kostenlimit greift oder du stoppst.
- **Auswertung:** Die Zahlen kommen aus der Buchführung. Für jeden Agenten gibt es eine Abrechnung mit Gewinn oder Verlust, Geld und Bestand getrennt. Auf Wunsch schreibt ein Modell eine Zusammenfassung dazu, die kann irren. Das Protokoll gibt es als Markdown.

Der „Automat“ ohne KI kann nur kaufen und verkaufen, nicht makeln und nicht backen.

Nach einem Update rechnet `.venv/bin/python manage.py neu_auswerten` die Zahlen alter Läufe neu aus. Protokolle und Zusammenfassungen bleiben, wie sie sind.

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
