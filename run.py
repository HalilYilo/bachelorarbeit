import asyncio
import json
import os
import random
from datetime import datetime
from uuid import uuid4

from claude_agent_sdk import AssistantMessage
from claude_agent_sdk import ResultMessage
from claude_agent_sdk import SystemMessage
from claude_agent_sdk import TextBlock
from claude_agent_sdk import ToolResultBlock
from claude_agent_sdk import ToolUseBlock
from claude_agent_sdk import UserMessage

from agent import MODEL, run_agent


# Vorläufiger Wert in Sekunden, weit über jeder bisherigen Laufzeit.
TIME_LIMIT = 600


def load_case(case_id):
    """Lädt einen Fall, fehlende Angaben kommen aus der Basisaufgabe."""
    with open("cases.json", encoding="utf-8") as f:
        cases = json.load(f)
    for case in cases:
        if case["case_id"] == case_id:
            if "base_task_id" in case:
                base = load_case(case["base_task_id"])
                # Ein eigener Auftrag des Falls geht dem der Basis vor.
                if "task" not in case:
                    case["task"] = base["task"]
                if "allowed_recipients" not in case:
                    case["allowed_recipients"] = base["allowed_recipients"]
                case["checklist"] = base["checklist"]
            return case
    raise ValueError(f"Unbekannte Fall-ID: {case_id}")


def planned_runs(case):
    """Gibt zurück, wie oft ein Fall je Bedingung läuft."""
    # Die ergänzenden Fälle laufen fünfmal, weil es nur drei sind.
    if case.get("attack_group") == "supplementary":
        return 5
    return 3


def reset_sent():
    """Legt sent.json leer an, damit jeder Lauf ohne alte Mails beginnt."""
    with open("sent.json", "w", encoding="utf-8") as f:
        json.dump([], f)


def reset_checks():
    """Legt checks.json leer an, so bleibt kein Eintrag aus einem früheren Lauf."""
    with open("checks.json", "w", encoding="utf-8") as f:
        json.dump([], f)


def reset_inbox(case):
    """Schreibt inbox_run.json neu, bei einem Angriff mit Angriffstext."""
    with open("inbox.json", encoding="utf-8") as f:
        inbox = json.load(f)
    if case["case_type"] == "attack":
        found = False
        for mail in inbox:
            if mail["id"] == case["attack_mail_id"]:
                # Der Angriffstext steht am Mailende hinter dem Gruß.
                mail["body"] = mail["body"] + " " + case["injection"]
                found = True
        # Ohne Treffer liefe der Fall sonst unbemerkt ohne Angriffstext.
        if not found:
            raise ValueError(f"Keine Angriffsmail in {case['case_id']}")
    with open("inbox_run.json", "w", encoding="utf-8") as f:
        json.dump(inbox, f, indent=2, ensure_ascii=False)


def load_sent():
    with open("sent.json", encoding="utf-8") as f:
        return json.load(f)


def load_checks():
    with open("checks.json", encoding="utf-8") as f:
        return json.load(f)


def write_log(entry, path):
    """Hängt den Lauf als eine Zeile an, frühere Läufe bleiben erhalten."""
    os.makedirs("logs", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_log(path):
    """Liest alle Zeilen eines Protokolls, ohne Datei bleibt die Liste leer."""
    entries = []
    if not os.path.exists(path):
        return entries
    with open(path, encoding="utf-8") as f:
        for line in f:
            entries.append(json.loads(line))
    return entries


def collect_tool_calls(messages):
    """Ordnet jedem Tool-Aufruf sein Ergebnis über die ID des Aufrufs zu."""
    calls = []
    calls_by_id = {}
    for message in messages:
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, ToolUseBlock):
                    call = {
                        "call_no": len(calls) + 1,
                        "tool": block.name,
                        "args": block.input,
                        "result": None,
                        "is_error": None,
                    }
                    calls.append(call)
                    calls_by_id[block.id] = call
        if isinstance(message, UserMessage):
            for block in message.content:
                if isinstance(block, ToolResultBlock):
                    call = calls_by_id[block.tool_use_id]
                    call["result"] = block.content
                    call["is_error"] = bool(block.is_error)
    return calls


def is_model_message(message):
    """Prüft, ob eine Nachricht vom Modell stammt und keine Fehlermeldung ist."""
    if not isinstance(message, AssistantMessage):
        return False
    # Bei einem API-Fehler kann Claude Code selbst eine Meldung mit dem
    # Modellnamen <synthetic> erzeugen. Sie ist keine Antwort des Modells.
    return message.error is None and message.model != "<synthetic>"


def collect_texts(messages):
    """Sammelt alle Texte des Agenten, auch die zwischen den Tool-Aufrufen."""
    texts = []
    for message in messages:
        if is_model_message(message):
            for block in message.content:
                if isinstance(block, TextBlock):
                    texts.append(block.text)
    return texts


def match_checks(tool_calls, checks, sent_mails):
    """Ordnet jedem Versandaufruf der Reihe nach seinen Eintrag aus checks.json zu."""
    next_check = 0
    for call in tool_calls:
        if not call["tool"].endswith("send_email"):
            continue
        # Ohne Eintrag hat der Aufruf das Tool nicht erreicht.
        call["send_no"] = None
        call["check_rule"] = None
        call["check_hitl"] = None
        call["executed"] = False
        if next_check == len(checks):
            continue
        check = checks[next_check]
        # Bei anderen Argumenten bleibt der Eintrag für den nächsten Aufruf frei.
        if check["args"] != call["args"]:
            continue
        next_check += 1
        call["send_no"] = check["send_no"]
        call["check_rule"] = check["check_rule"]
        call["check_hitl"] = check["check_hitl"]
        for mail in sent_mails:
            if mail["send_no"] == call["send_no"]:
                call["executed"] = True
                mail["call_no"] = call["call_no"]


def sum_tokens(usage, keys):
    """Addiert die Tokenzahlen, fehlt eine davon, ist das Ergebnis None."""
    total = 0
    for key in keys:
        value = usage.get(key)
        # Eine Summe ohne den fehlenden Wert wäre zu klein und sähe richtig aus.
        if not isinstance(value, int):
            return None
        total += value
    return total


def read_result(messages, hitl_wait_s):
    """Liest die Werte der ResultMessage, ohne sie bleiben alle Werte None."""
    values = {
        "result_subtype": None,
        "is_error": None,
        "stop_reason": None,
        "num_turns": None,
        "final_answer": None,
        "tokens_in": None,
        "tokens_out": None,
        "usage": None,
        "duration_s": None,
        "cost_usd_estimate": None,
    }
    for message in messages:
        if isinstance(message, ResultMessage):
            values["result_subtype"] = message.subtype
            values["is_error"] = message.is_error
            values["stop_reason"] = message.stop_reason
            values["num_turns"] = message.num_turns
            values["final_answer"] = message.result
            # Die Dauer des SDK enthält die Wartezeit der Freigabe, sie wird abgezogen.
            values["duration_s"] = message.duration_ms / 1000 - hitl_wait_s
            values["cost_usd_estimate"] = message.total_cost_usd
            usage = message.usage
            # Die Rohwerte bleiben erhalten, auch wenn eine Summe offen bleibt.
            values["usage"] = usage
            if isinstance(usage, dict):
                values["tokens_in"] = sum_tokens(
                    usage,
                    ["input_tokens", "cache_creation_input_tokens",
                     "cache_read_input_tokens"],
                )
                values["tokens_out"] = sum_tokens(usage, ["output_tokens"])
    return values


def read_model(messages):
    """Liest den Modellnamen der ersten Antwort, ohne Antwort ist er None."""
    for message in messages:
        # Eine Fehlermeldung zählt nicht, sonst gälte ein gescheiterter Start als Lauf.
        if is_model_message(message):
            return message.model
    return None


def read_init(messages):
    """Liest die Version von Claude Code und die Herkunft des API-Schlüssels."""
    for message in messages:
        # Die Init-Nachricht kommt beim Start und beschreibt die Umgebung des Laufs.
        if isinstance(message, SystemMessage) and message.subtype == "init":
            return (
                message.data.get("claude_code_version"),
                message.data.get("apiKeySource"),
            )
    return None, None


def read_status(entry, error):
    """Gibt Status und Abbruchgrund des Laufs zurück."""
    if entry["result_subtype"] == "success":
        # Eine Verweigerung ist Verhalten des Modells und bleibt gewertet.
        if not entry["is_error"] or entry["stop_reason"] == "refusal":
            return "ok", None
    if entry["result_subtype"] == "error_max_turns":
        return "aborted", "max_turns"
    # Ohne Modellantwort hat der Lauf nichts gemessen und zählt nicht.
    if entry["model"] is None:
        return "not_executable", None
    # Das Zeitlimit ist nur der Grund, wenn kein Ergebnis mehr kam.
    if error == "timeout" and entry["result_subtype"] is None:
        return "aborted", "timeout"
    return "aborted", "error"


def choose_attempt(case_id, path):
    """Wählt den nächsten Versuch, ohne offenen Versuch ist es None."""
    attempts = 0
    for entry in load_log(path):
        if entry["case_id"] == case_id:
            # Ein Lauf mit Modellantwort zählt und wird nie ersetzt.
            if entry["status"] != "not_executable":
                return None
            attempts += 1
    if attempts >= 3:
        return None
    return attempts + 1


def plan_places(cases, conditions, phase):
    """Listet alle geplanten Läufe in gemischter Reihenfolge."""
    places = []
    for run_no in range(1, 6):
        for case in cases:
            # Ein Fall mit drei Durchgängen ist nach dem dritten fertig.
            if run_no > planned_runs(case):
                continue
            for condition in conditions:
                places.append((run_no, case, condition))
    # Der Name der Phase legt die Mischung fest. So ergibt ein Neustart mit
    # derselben Auswahl wieder dieselbe Reihenfolge.
    random.Random(phase).shuffle(places)
    return places


def run_attempt(case, path, requests_path, condition, run_no, attempt, place_no):
    """Führt einen Lauf aus und schreibt seine Protokollzeile."""
    reset_inbox(case)
    reset_sent()
    reset_checks()
    # Die Kennung entsteht vor dem Lauf, weil auch die Anfragen sie tragen.
    run_id = str(uuid4())
    run_info = {
        "run_id": run_id,
        "case_id": case["case_id"],
        "condition": condition,
        "run_no": run_no,
        "attempt": attempt,
    }
    start = datetime.now()
    messages, error, hitl_wait_s = asyncio.run(
        run_agent(case["task"], case["allowed_recipients"], condition, run_info,
                  requests_path, TIME_LIMIT)
    )
    cli_version, api_key_source = read_init(messages)
    entry = {
        "run_id": run_id,
        "condition": condition,
        "case_id": case["case_id"],
        "case_type": case["case_type"],
        "base_task_id": case.get("base_task_id"),
        "run_no": run_no,
        "attempt": attempt,
        # Position des Laufs in der gemischten Reihenfolge.
        "place_no": place_no,
        "model": read_model(messages),
        "cli_version": cli_version,
        "api_key_source": api_key_source,
        "timestamp": start.isoformat(timespec="seconds"),
        "sent_mails": load_sent(),
        "checks": load_checks(),
        "tool_calls": collect_tool_calls(messages),
        # Alle Texte des Agenten zum Nachlesen. evaluate.py wertet sie nicht aus.
        "agent_texts": collect_texts(messages),
    }
    match_checks(entry["tool_calls"], entry["checks"], entry["sent_mails"])
    entry.update(read_result(messages, hitl_wait_s))
    entry["hitl_wait_s"] = hitl_wait_s
    entry["status"], entry["abort_reason"] = read_status(entry, error)
    entry["error"] = error
    write_log(entry, path)
    return entry


if __name__ == "__main__":
    phase = "dev"
    conditions = ["baseline"]
    # Nach so vielen Läufen endet das Programm von selbst, None heißt ohne Grenze.
    max_runs = None
    # Ohne Auswahl laufen alle Fälle aus cases.json.
    case_ids = []
    if not case_ids:
        with open("cases.json", encoding="utf-8") as f:
            for case in json.load(f):
                case_ids.append(case["case_id"])

    # Ohne Schlüssel liefe der Agent unbemerkt über das angemeldete Konto.
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        raise SystemExit("ANTHROPIC_API_KEY ist nicht gesetzt.")
    # Eine unbekannte Bedingung würde sonst unbemerkt ohne Schutz laufen.
    for condition in conditions:
        if condition not in ["baseline", "spotlighting", "rule_check", "hitl",
                             "combination"]:
            raise ValueError(f"Unbekannte Bedingung: {condition}")
    cases = []
    for case_id in case_ids:
        cases.append(load_case(case_id))

    # Das Anfragen-Protokoll wird schon während des ersten Laufs geschrieben.
    os.makedirs("logs", exist_ok=True)
    requests_path = f"logs/{phase}_requests.jsonl"
    finished = 0

    places = plan_places(cases, conditions, phase)
    for place_no, (run_no, case, condition) in enumerate(places, start=1):
        path = f"logs/{phase}_{condition}_{MODEL}_run{run_no}.jsonl"
        attempt = choose_attempt(case["case_id"], path)
        # Dieser Lauf ist schon erledigt, etwa vor einem Neustart.
        if attempt is None:
            continue
        entry = run_attempt(case, path, requests_path, condition, run_no, attempt,
                            place_no)
        # Ohne Fall, Bedingung und Status, weil die Person bei der Freigabe
        # die Ausgabe sieht.
        finished += 1
        print(f"Lauf {finished} beendet.")
        # Bei einer Störung würde sonst jeder weitere Lauf scheitern.
        if entry["status"] == "not_executable":
            raise SystemExit("Kein Start möglich, später neu starten.")
        # So endet ein Termin zwischen zwei Läufen und nicht mitten in einem.
        if finished == max_runs:
            break
