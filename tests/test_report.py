import importlib
from datetime import date, datetime, timedelta, timezone

TODAY = date.today()


def _d(n):
    return (TODAY + timedelta(days=n)).isoformat()


def _mk(client, **kw):
    res = client.post("/api/notes?ctx=work", json={"content": "x", **kw})
    assert res.status_code == 201, res.text
    return res.json()


def _set_completed(note_id, days_ago):
    engine = importlib.import_module("db.engine")
    models = importlib.import_module("db.models")
    with engine.get_session() as s:
        n = s.get(models.Note, note_id)
        n.completed_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
        s.add(n)
        s.commit()


def test_completed_at_tracks_status_changes(client):
    n = _mk(client, content="t", status="todo")
    engine = importlib.import_module("db.engine")
    models = importlib.import_module("db.models")

    def completed():
        with engine.get_session() as s:
            return s.get(models.Note, n["id"]).completed_at

    assert completed() is None
    client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "done"})
    first = completed()
    assert first is not None
    client.patch(f"/api/notes/{n['id']}?ctx=work", json={"content": "t2"})          # altra modifica: data invariata
    assert completed() == first
    client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "wip"})          # riaperto
    assert completed() is None
    client.patch(f"/api/notes/{n['id']}/move?ctx=work", json={"status": "done", "column_ids": [n["id"]]})
    assert completed() is not None                                                  # anche dalla Board
    assert _mk(client, content="nato fatto", status="done") and True


def _seed(client):
    done_recent = _mk(client, content="analisi anomalie completata", cliente="DB", project="EVOGAR", status="todo")
    client.patch(f"/api/notes/{done_recent['id']}?ctx=work", json={"status": "done"})
    done_old = _mk(client, content="vecchio lavoro chiuso", cliente="DB", project="EVOGAR", status="todo")
    client.patch(f"/api/notes/{done_old['id']}?ctx=work", json={"status": "done"})
    _set_completed(done_old["id"], 30)
    _mk(client, content="sviluppo script", cliente="DB", project="EVOGAR", status="wip", assignee="luca")
    _mk(client, content="attendo accessi", cliente="DB", project="EVOGAR", status="waiting", followup_date=_d(1))
    _mk(client, content="utenze bloccate", cliente="DB", project="EVOGAR", status="blocked")
    _mk(client, content="consegna scaduta", cliente="DB", project="EVOGAR", status="todo", due_date=_d(-3))
    _mk(client, content="rilascio", cliente="DB", project="EVOGAR", status="todo", due_date=_d(5), priority="high")
    _mk(client, content="lontano", cliente="DB", project="EVOGAR", status="todo", due_date=_d(60))
    _mk(client, content="verbale: deciso modulo utenze", cliente="DB", project="EVOGAR")
    _mk(client, content="altro progetto", cliente="DB", project="MONITORING TOOL", status="wip")
    _mk(client, content="altro cliente", cliente="BETA", project="FINOPS", status="wip")


def _report(client, qs="cliente=DB&project=EVOGAR&days=7"):
    res = client.get(f"/api/hub/report?ctx=work&{qs}")
    assert res.status_code == 200
    return res.json()


def test_project_report_sections_and_content(client):
    _seed(client)
    r = _report(client)
    md = r["markdown"]
    assert md.startswith("# Stato avanzamento — DB › EVOGAR\n")
    assert "## Sintesi" in md and "- Completate nel periodo: 1" in md
    assert "Attività aperte: 6 (di cui 1 in ritardo)" in md          # wip, waiting, blocked, scaduta, rilascio, lontano
    assert "In attesa o bloccate: 2" in md
    assert f"Prossima scadenza: {(TODAY + timedelta(days=5)).strftime('%d/%m/%Y')}" in md
    # sezioni e contenuto
    assert "## Completato\n- analisi anomalie completata" in md and "vecchio lavoro chiuso" not in md
    assert "- sviluppo script *(referente: luca)*" in md
    assert "## In attesa / bloccate" in md and "attendo accessi *(in attesa)*" in md and "utenze bloccate *(bloccata)*" in md
    assert "## In ritardo\n- consegna scaduta" in md
    assert "rilascio *(scadenza" in md and "priorità alta" in md
    assert "lontano" not in md                                         # fuori dall'orizzonte di 14 giorni
    assert "## Appunti del periodo" in md and "verbale: deciso modulo utenze" in md
    # niente dati di altri progetti/clienti, niente informazioni interne (sollecito)
    assert "altro progetto" not in md and "altro cliente" not in md and "sollecit" not in md.lower()
    assert r["filename"] == f"Avanzamento_DB_EVOGAR_{TODAY.isoformat()}"
    assert "#" not in "".join(l for l in md.splitlines() if l.startswith("## ") and any(ord(c) > 0x2000 for c in l))  # niente emoji nei titoli


def test_client_report_prefixes_project_and_period_changes(client):
    _seed(client)
    md = _report(client, "cliente=DB&days=7")["markdown"]
    assert md.startswith("# Stato avanzamento — DB\n")
    assert "- **EVOGAR** — sviluppo script" in md and "- **MONITORING TOOL** — altro progetto" in md
    assert "altro cliente" not in md
    wide = _report(client, "cliente=DB&project=EVOGAR&days=60")["markdown"]
    assert "vecchio lavoro chiuso" in wide and "Completate nel periodo: 2" in wide


def test_sections_selection_and_empty(client):
    _seed(client)
    md = _report(client, "cliente=DB&project=EVOGAR&sections=done,overdue")["markdown"]
    assert "## Completato" in md and "## In ritardo" in md
    assert "## In corso" not in md and "## In attesa" not in md and "## Appunti" not in md
    assert "## Sintesi" in md                                              # la sintesi c'è sempre
    empty = _report(client, "cliente=NESSUNO")["markdown"]
    assert "Nessuna attività registrata." in empty
    assert client.get("/api/hub/report?ctx=work&cliente=DB&days=0").status_code == 422


def test_report_export_roundtrip_to_docx(client, tmp_path):
    """Il Markdown prodotto si esporta con l'export esistente senza errori."""
    _seed(client)
    r = _report(client)
    res = client.post("/api/editor/export/docx", json={"content": r["markdown"], "filename": r["filename"]})
    assert res.status_code == 200 and res.content[:2] == b"PK"            # un .docx è uno zip
    html = client.post("/api/editor/export/pdf", json={"content": r["markdown"]}).text
    assert "Stato avanzamento" in html and "<li>" in html
