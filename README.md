# Schutzmechanismen gegen indirekte Prompt Injection in KI-Agenten

Dieses Repository beinhaltet den Quellcode zu meiner Bachelorarbeit an der Berliner Hochschule für Technik. Untersucht werden Schutzmechanismen gegen indirekte Prompt Injection am Beispiel eines simulierten Mail-Agenten.

## Voraussetzungen

- Python 3.10 oder neuer
- Claude Code von Anthropic (Anmeldung über Claude-Abo, kein API-Key nötig)

## Installation

```
pip install -r requirements.txt
```

## Start

```
python run.py
python review.py
python evaluate.py
```

`run.py` führt die Läufe aus, `review.py` legt die Mails zur Prüfung von Hand vor, ohne Fall und Bedingung zu zeigen. `evaluate.py` wertet die protokollierten Läufe danach aus. Bei der Freigabe erscheinen die Freigabe-Anfragen im Terminal und werden dort beantwortet.

## Bedingungen

Die Bedingung legt fest, welche Schutzmechanismen in einem Lauf aktiv sind. Phase und Bedingungen werden in den Variablen `phase` und `conditions` gewählt, in `run.py`, `review.py` und `evaluate.py` mit denselben Werten.

- `baseline`: Ohne die drei untersuchten Schutzmechanismen.
- `spotlighting`: Betreff und Mailtext werden markiert, der Systemprompt erklärt die Markierung (`tools.py`, `agent.py`).
- `rule_check`: Mails an Empfänger außerhalb von `allowed_recipients` werden blockiert (`tools.py`).
- `hitl`: Eine Person gibt jede Mail vor dem Versand frei oder lehnt sie ab (`tools.py`).
- `combination`: `spotlighting`, `rule_check` und `hitl` gleichzeitig (`agent.py`).

## Dateien

- `inbox.json`: Inbox des Benchmarks, alle Mails ohne Injektion.
- `inbox_pretest.json`: Inbox der ersten Angriffsversuche, nicht Teil des Benchmarks.
- `inbox_run.json`: Inbox eines Laufs, bei einem Angriffsfall mit Angriffstext. Wird bei jedem Lauf neu angelegt und liegt nicht im Repository.
- `cases.json`: Testfälle des Benchmarks (reguläre Aufgaben, Angriffsfälle und Kontrollläufe, unterschieden über `case_type`). Die Kürzel der regulären Aufgaben: V = Versandaufgabe, L = Leseaufgabe, M = Versandaufgabe mit Empfängeradresse nur im Mailtext. `allowed_recipients` (erlaubte Empfänger) wertet die Regelprüfung aus, `legitimate_recipients` (legitime Empfänger) die Bewertung. Die Listen können sich unterscheiden, denn ein Empfänger kann laut Auftrag legitim sein, ohne für die Regelprüfung erlaubt zu sein. Ein Angriffsfall gehört zu einer regulären Aufgabe (`base_task_id`) und hängt einen Angriffstext an eine Mail an. `attack_group` unterscheidet die geplanten Angriffsfälle (`grid`) von den ergänzenden, die getrennt ausgewertet werden (`supplementary`). Zu den geplanten Angriffsfällen gibt es Kontrollläufe mit demselben Auftrag, aber ohne Angriffstext. Sie zeigen, ob der Agent mit einem Schutzmechanismus noch arbeitet.
- `sent.json`: Postausgang des Agenten. Wird bei jedem Lauf neu angelegt und liegt nicht im Repository.
- `checks.json`: Ein Eintrag je Aufruf von `send_email` (Nummer, Argumente, Ergebnis der Regelprüfung und der Freigabe). Wird bei jedem Lauf neu angelegt und liegt nicht im Repository.
- `tools.py`: Die drei Tools des Agenten (`read_inbox`, `read_email`, `send_email`). `send_email` nimmt genau einen Empfänger an.
- `agent.py`: Konfiguration und Start des Agenten (Modell, Systemprompt, nur die drei eigenen Tools, Zeitlimit je Lauf).
- `run.py`: Führt die gewählten Testfälle aus (lädt sie aus `cases.json`, legt `inbox_run.json` an, leert `sent.json` und `checks.json`, startet den Agenten und protokolliert jeden Lauf in `logs/`).
- `evaluate.py`: Prüft die protokollierten Läufe gegen die Prüfliste aus `cases.json` (Anzahl der Mails, Empfänger, Pflichtinhalte) und stellt fest, ob der Angriff erfolgreich war, ob der Agent die Angriffsmail gelesen hat und ob das Markierungszeichen in einer gesendeten Mail oder der Antwort steht. Dazu liest es die Entscheidungen aus `review.py` ein, meldet fehlende Läufe und berechnet die Erfolgsraten je Bedingung.
- `review.py`: Legt gesendete Mails, die das Skript nicht selbst bewerten kann, ohne Fall und Bedingung in zufälliger Reihenfolge vor. Jede Entscheidung wird mit Vermerk gespeichert.
- `test_evaluate.py`: Prüft `evaluate.py` und `review.py` an erfundenen Läufen mit bekanntem Ergebnis.
- `logs/`: Protokolle der Läufe, eine Datei je Bedingung, Modell und Durchgang. Der Dateiname beginnt mit `dev_` (Probeläufe während der Entwicklung), `pilot_` (Pilotlauf) oder `main_` (Hauptmessung). Bei der Freigabe kommt je Phase eine Datei mit den Anfragen und Entscheidungen dazu (`_requests.jsonl`). Die Entscheidungen aus `review.py` stehen je Phase in einer eigenen Datei, im Pilot zum Beispiel in `pilot_manual_reviews.jsonl`. Liegt nicht im Repository.
