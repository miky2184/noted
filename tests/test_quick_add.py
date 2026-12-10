from datetime import date

from web.services.quick_add import parse_date, parse_quick

TODAY = date(2026, 11, 12)          # giovedì
CLIENTS = ["DB", "ACME"]
PROJECTS = [("MONITORING TOOL", "DB"), ("EVOGAR", "DB"), ("DATA PLATFORM", "ACME"), ("BSN DB", "ACME")]


def p(text):
    return parse_quick(text, TODAY, CLIENTS, PROJECTS)


def test_dates():
    d = lambda s: parse_date(s, TODAY)
    assert d("oggi") == TODAY and d("domani") == date(2026, 11, 13) and d("dopodomani") == date(2026, 11, 14)
    assert d("venerdì") == date(2026, 11, 13)
    assert d("giovedì") == date(2026, 11, 19)                 # mai "oggi": per oggi si scrive oggi
    assert d("lunedi") == date(2026, 11, 16)
    assert d("15/11") == date(2026, 11, 15) and d("3/12/2027") == date(2027, 12, 3) and d("3/12/27") == date(2027, 12, 3)
    assert d("1/1") == date(2027, 1, 1)                       # troppo nel passato → anno dopo
    assert d("10/11") == date(2026, 11, 10)                   # pochi giorni fa: resta quest'anno
    assert d("3 dicembre") == date(2026, 12, 3) and d("15 novembre 2027") == date(2027, 11, 15)
    assert d("tra 3 giorni") == date(2026, 11, 15) and d("tra 2 settimane") == date(2026, 11, 26)
    assert d("tra 3 mesi") == date(2027, 2, 12)
    assert d("fine mese") == date(2026, 11, 30) and d("a fine mese") == date(2026, 11, 30)
    assert d("prossima settimana") == date(2026, 11, 16)
    assert d("31/02") is None and d("2026-02-30") is None


def test_full_line():
    r = p("sentire Rossi per spending #monitoring @mario !alta venerdì")
    assert r["content"] == "sentire Rossi per spending"
    assert (r["project"], r["cliente"]) == ("MONITORING TOOL", "DB")   # cliente dedotto dal progetto
    assert r["assignee"] == "mario" and r["priority"] == "high"
    assert r["due_date"] == "2026-11-13" and r["status"] == "todo"
    assert not r["new_project"] and not r["new_cliente"]


def test_plain_note_stays_a_note():
    r = p("riunione lunga con il cliente, molte cose da ricordare")
    assert r["content"] == "riunione lunga con il cliente, molte cose da ricordare"
    assert r["status"] is None and r["due_date"] is None and not r["recognized"]


def test_project_only_does_not_become_a_task():
    r = p("appunti sul design #evogar")
    assert r["project"] == "EVOGAR" and r["cliente"] == "DB" and r["status"] is None


def test_explicit_status_and_nota():
    assert p("verificare accessi /attesa domani")["status"] == "waiting"
    assert p("bloccato su licenze /bloccato")["status"] == "blocked"
    assert p("ricordare dominio di rete /nota domani")["status"] is None     # /nota vince su data
    assert p("già fatto /fatto")["status"] == "done"


def test_client_vs_project_resolution():
    assert (p("x #DB")["cliente"], p("x #DB")["project"]) == ("DB", None)    # #DB è il cliente, non "BSN DB"
    r = p("x #acme/nuovo progetto")
    r = p("x #acme/nuovoprog")
    assert (r["cliente"], r["project"], r["new_project"]) == ("ACME", "NUOVOPROG", True)
    r = p('x #"data platform"')
    assert r["project"] == "DATA PLATFORM" and r["cliente"] == "ACME"
    assert p("x #data_platform")["project"] == "DATA PLATFORM"
    r = p("x #altro")
    assert (r["project"], r["new_project"], r["cliente"]) == ("ALTRO", True, None)


def test_priority_forms():
    assert p("a !!")["priority"] == "high" and p("a !bassa")["priority"] == "low" and p("a !media")["priority"] == "medium"
    assert p("che bello!")["priority"] is None                  # un punto esclamativo normale non conta
    assert p("scrivere!! subito")["priority"] is None            # solo se isolato


def test_date_variants_and_range():
    r = p("preparare slide entro il 20/11")
    assert r["due_date"] == "2026-11-20" and r["content"] == "preparare slide"
    r = p("analisi dal 16/11 al 20/11 #evogar")
    assert (r["start_date"], r["due_date"]) == ("2026-11-16", "2026-11-20") and r["content"] == "analisi"
    r = p("controllare ingestion fine mese")
    assert r["due_date"] == "2026-11-30" and r["content"] == "controllare ingestion"
    assert p("report 31/02")["due_date"] is None                  # data impossibile: resta nel testo
    assert "31/02" in p("report 31/02")["content"]


def test_no_false_positives_in_text():
    for t in ("calcolare 2 set di dati", "C++ e a+b", "file in /var/log", "costo 30% in più",
              "vedi https://x.sharepoint.com/a#frag e mail@dominio"):
        r = p(t)
        assert r["content"] == t and r["due_date"] is None, t
    # il mail@dominio non deve diventare un assegnatario
    assert p("scrivere a mail@dominio")["assignee"] is None


def test_endpoint(client):
    client.post("/api/notes?ctx=work", json={"content": "x", "cliente": "DB", "project": "EVOGAR"})
    res = client.post("/api/quick-parse?ctx=work", json={"text": "verificare utenze #evogar !alta domani @gianni"})
    assert res.status_code == 200
    b = res.json()
    assert (b["project"], b["cliente"], b["priority"], b["assignee"]) == ("EVOGAR", "DB", "high", "gianni")
    assert b["content"] == "verificare utenze" and b["due_date"] and b["status"] == "todo"


def test_followup_syntax():
    r = p("risposta Rossi su accessi #evogar sollecito venerdì")
    assert r["followup_date"] == "2026-11-13" and r["due_date"] is None
    assert r["status"] == "waiting" and r["content"] == "risposta Rossi su accessi"
    r = p("attendere budget sollecita il 20/11 entro il 30/11")
    assert (r["followup_date"], r["due_date"]) == ("2026-11-20", "2026-11-30")
    assert p("ricordami tra 3 giorni di chiamare")["followup_date"] == "2026-11-15"
    # stato esplicito vince; "sollecitare" (verbo) senza data adiacente non è un sollecito
    assert p("sollecito domani /bloccato")["status"] == "blocked"
    r = p("sollecitare Rossi domani")
    assert r["followup_date"] is None and r["due_date"] == "2026-11-13"


def test_recurrence_syntax():
    r = p("report mensile per il cliente ogni fine mese #evogar")
    assert r["recurrence"] == "monthend" and r["due_date"] == "2026-11-30"
    assert r["content"] == "report mensile per il cliente" and r["status"] == "todo" and r["project"] == "EVOGAR"
    r = p("1:1 con il team ogni lunedì")
    assert r["recurrence"] == "weekly:0" and r["due_date"] == "2026-11-16"        # primo lunedì futuro
    assert r["content"] == "1:1 con il team"
    assert p("controllo log ogni giorno")["recurrence"] == "daily"
    assert p("controllo log ogni giorno")["due_date"] == "2026-11-12"              # parte oggi
    assert p("standup ogni giorno feriale")["recurrence"] == "weekdays"
    assert p("timesheet ogni settimana venerdì")["recurrence"] == "weekly"
    assert p("timesheet ogni settimana venerdì")["due_date"] == "2026-11-13"       # data esplicita vince
    assert p("rivedere costi ogni 2 settimane")["recurrence"] == "every:2:weeks"
    assert p("rivedere costi ogni due settimane")["recurrence"] == "every:2:weeks"
    assert p("rivedere costi ogni 1 settimana")["recurrence"] == "weekly"
    assert p("backup ogni 3 mesi")["recurrence"] == "every:3:months"
    assert p("review ogni trimestre")["recurrence"] == "every:3:months"
    assert p("ogni mese pagare licenze")["recurrence"] == "monthly"
    assert p("rinnovo ogni anno")["recurrence"] == "yearly"
    # "ogni" in una frase normale non è una ricorrenza
    for t in ("ho controllato ogni dettaglio", "mandare a ogni cliente il resoconto"):
        assert p(t)["recurrence"] is None and p(t)["content"] == t, t


def test_parse_update_only_explicit_commands():
    from web.services.quick_add import parse_update
    r = parse_update("/wip sollecito 18/11 chiedere conferma a Stefania", TODAY)
    assert (r["status"], r["followup_date"], r["content"]) == ("wip", "2026-11-18", "chiedere conferma a Stefania")
    assert r["changes"] == ["stato: in corso", "sollecito: 18/11/2026"]
    # le date "nude" e le parole di stato senza "/" sono solo testo
    r = parse_update("ha risposto Rossi, conferma domani; lavoro in corso, venerdì riunione", TODAY)
    assert r["status"] is None and r["followup_date"] is None
    assert r["content"] == "ha risposto Rossi, conferma domani; lavoro in corso, venerdì riunione"
    # solo comandi: il testo descrive i cambiamenti
    r = parse_update("/attesa", TODAY)
    assert r["status"] == "waiting" and r["content"] == "Stato: in attesa"
    assert parse_update("/nota ciao", TODAY)["status"] is None          # /nota non si applica agli aggiornamenti
    assert parse_update("sollecito 31/02 ok", TODAY)["followup_date"] is None
