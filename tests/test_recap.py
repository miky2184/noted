import importlib
from datetime import date, datetime, timedelta, timezone

TODAY = date.today()


def _d(n):
    return (TODAY + timedelta(days=n)).isoformat()


def _mk(client, ctx="work", **kw):
    res = client.post(f"/api/notes?ctx={ctx}", json={"content": "x", **kw})
    assert res.status_code == 201, res.text
    return res.json()


def _backdate(note_id, created_days=None, completed_days=None):
    engine = importlib.import_module("db.engine")
    models = importlib.import_module("db.models")
    with engine.get_session() as s:
        n = s.get(models.Note, note_id)
        if created_days is not None:
            n.created_at = datetime.now(timezone.utc) - timedelta(days=created_days)
        if completed_days is not None:
            n.completed_at = datetime.now(timezone.utc) - timedelta(days=completed_days)
        s.add(n)
        s.commit()


def _facts(kind="daily", ctx="work"):
    from ai.recap_facts import build_facts
    engine = importlib.import_module("db.engine")
    with engine.get_session() as s:
        return build_facts(s, ctx, kind)


def _seed(client):
    old_done = _mk(client, content="analisi anomalie (task di una settimana fa, chiuso oggi)", cliente="DB",
                   project="MONITORING TOOL", status="todo")
    _backdate(old_done["id"], created_days=8)
    client.patch(f"/api/notes/{old_done['id']}?ctx=work", json={"status": "done"})
    updated = _mk(client, content="fatturazione personale", cliente="DB", project="MONITORING TOOL", status="wip")
    client.post(f"/api/notes/{updated['id']}/updates?ctx=work", json={"content": "in attesa esecuzione AMS"})
    _mk(client, content="nuova attività di oggi", status="todo")
    _mk(client, content="appunto libero di oggi")
    client.post("/api/meeting?ctx=work", json={"title": "SAL Evogar", "decisions": "Partire dal modulo utenze",
                                                "actions": "Inviare il piano", "cliente": "DB", "project": "EVOGAR"})
    _mk(client, content="consegna scaduta", status="todo", due_date=_d(-3))
    _mk(client, content="attendo accessi", status="waiting", followup_date=_d(0))
    _mk(client, content="utenze bloccate", status="blocked")
    _mk(client, content="rilascio imminente", status="todo", due_date=_d(4))
    _mk(client, content="scadenza lontana", status="todo", due_date=_d(40))
    client.post("/api/notes?ctx=home", json={"content": "altro contesto", "status": "done"})
    return old_done, updated


def test_facts_see_what_really_happened_today(client):
    old_done, updated = _seed(client)
    f = _facts()
    # il task creato 8 giorni fa e chiuso oggi c'è (il vecchio recap non lo vedeva)
    assert [n.id for n in f.completed] == [old_done["id"]]
    assert [(n.id, u.content) for n, u in f.updates] == [(updated["id"], "in attesa esecuzione AMS")]
    assert sorted(n.content for n in f.created) == ["attendo accessi", "consegna scaduta", "fatturazione personale",
                                                      "nuova attività di oggi", "rilascio imminente", "scadenza lontana", "utenze bloccate"]
    assert [n.content for n in f.notes] == ["appunto libero di oggi"]
    assert [(m["title"], m["decisions"], m["actions"]) for _, m in f.meetings] == [("SAL Evogar", ["Partire dal modulo utenze"], ["Inviare il piano"])]
    # da seguire: ogni task in una sola categoria, nell'ordine sollecito > ritardo > attesa > scadenza
    assert [n.content for n in f.followups] == ["attendo accessi"]
    assert [n.content for n in f.overdue] == ["consegna scaduta"]
    assert [n.content for n in f.blocked] == ["utenze bloccate"]
    assert [n.content for n in f.upcoming] == ["rilascio imminente"]            # quella a 40 giorni no
    assert not f.is_empty() and f.count() > 0


def test_facts_are_scoped_to_context_and_period(client):
    _seed(client)
    assert _facts(ctx="home").completed == [] or all(n.content == "altro contesto" for n in _facts(ctx="home").completed)
    w = _facts("weekly")
    assert w.start == TODAY - timedelta(days=6) and w.end == TODAY
    d = _mk(client, content="chiuso 3 giorni fa", status="todo")
    client.patch(f"/api/notes/{d['id']}?ctx=work", json={"status": "done"})
    _backdate(d["id"], created_days=5, completed_days=3)
    assert "chiuso 3 giorni fa" not in [n.content for n in _facts("daily").completed]
    assert "chiuso 3 giorni fa" in [n.content for n in _facts("weekly").completed]


def test_prompt_contains_only_facts_and_no_gantt_leftovers(client):
    _seed(client)
    from ai.recap import build_prompt
    prompt = build_prompt(_facts())
    assert "Stream" not in prompt and "Gantt" not in prompt and "milestone" not in prompt.lower()
    for expected in ("analisi anomalie", "in attesa esecuzione AMS", "SAL Evogar", "Partire dal modulo utenze",
                     "consegna scaduta", "attendo accessi", "rilascio imminente", "[N"):
        assert expected in prompt, expected
    assert "scadenza lontana" not in prompt.split("## 🗓")[-1] if "## 🗓" in prompt else True
    assert "altro contesto" not in prompt                                     # altri contesti non entrano
    assert "Usa SOLO i fatti" in prompt and "non inventare" in prompt.lower()


def test_daily_recap_uses_ai_streams_and_saves(client, monkeypatch):
    _seed(client)
    llm = importlib.import_module("ai.llm")
    monkeypatch.setattr(llm, "check_available", lambda: None)
    prompts = []
    monkeypatch.setattr(llm, "stream", lambda prompt, **kw: (prompts.append(prompt), iter(["**✅ Completato**\n", "- chiusa l'analisi [N1]"]))[1])
    res = client.post("/api/recap?ctx=work")
    assert res.status_code == 200 and res.text == "**✅ Completato**\n- chiusa l'analisi [N1]"
    assert "SAL Evogar" in prompts[0] and "analisi anomalie" in prompts[0]
    recent = client.get("/api/recaps/recent?ctx=work&days=1").json()
    assert recent[0]["summary"] == res.text and recent[0]["notes_count"] > 0


def test_recap_without_ollama_still_returns_the_facts(client, monkeypatch):
    _seed(client)
    llm = importlib.import_module("ai.llm")

    def down():
        raise llm.LLMUnavailable("Ollama non raggiungibile")
    monkeypatch.setattr(llm, "check_available", down)
    res = client.post("/api/recap?ctx=work")
    assert res.status_code == 200
    assert res.text.startswith("_Riepilogo senza elaborazione AI")
    for expected in ("## ✅ Completato", "analisi anomalie", "## 🔄 Novità e aggiornamenti", "in attesa esecuzione AMS",
                     "## 📌 Meeting e decisioni", "Partire dal modulo utenze", "## ⚠️ Da seguire", "consegna scaduta",
                     "## 🗓 Scadenze nei prossimi 7 giorni", "rilascio imminente"):
        assert expected in res.text, expected
    assert client.get("/api/recaps/recent?ctx=work&days=1").json()[0]["summary"] == res.text      # salvato


def test_recap_with_no_activity_does_not_call_the_model(client, monkeypatch):
    llm = importlib.import_module("ai.llm")
    monkeypatch.setattr(llm, "check_available", lambda: None)
    monkeypatch.setattr(llm, "stream", lambda *a, **k: (_ for _ in ()).throw(AssertionError("non serve il modello")))
    _mk(client, content="solo un task aperto, nessuna attività oggi", status="todo", due_date=_d(-3))
    _backdate(1, created_days=10)                                             # creato 10 giorni fa: oggi non è successo nulla
    assert client.post("/api/recap?ctx=work").status_code == 404
    assert client.post("/api/recap/weekly?ctx=work").status_code == 404


def test_interrupted_recap_is_not_saved(client, monkeypatch):
    _seed(client)
    llm = importlib.import_module("ai.llm")
    monkeypatch.setattr(llm, "check_available", lambda: None)

    def broken(prompt, **kw):
        yield "parziale"
        raise llm.LLMError("Ollama timeout")
    monkeypatch.setattr(llm, "stream", broken)
    res = client.post("/api/recap?ctx=work")
    assert res.text.startswith("parziale") and "Ollama timeout" in res.text
    assert client.get("/api/recaps/recent?ctx=work&days=1").json() == []


def test_weekly_recap_and_scheduled_recap(client, monkeypatch):
    _seed(client)
    llm = importlib.import_module("ai.llm")
    monkeypatch.setattr(llm, "check_available", lambda: None)
    prompts = []
    monkeypatch.setattr(llm, "stream", lambda prompt, **kw: (prompts.append(prompt), iter(["settimana ok"]))[1])
    assert client.post("/api/recap/weekly?ctx=work").text == "settimana ok"
    assert "settimana" in prompts[0] and "Completato questa settimana" in prompts[0]
    # recap automatico: salvato una sola volta al giorno, con o senza Ollama
    svc = importlib.import_module("web.services.recap_service")
    client.delete(f"/api/recaps/{client.get('/api/recaps/recent?ctx=work&days=1').json()[0]['id']}")
    saved, n = svc.generate_scheduled_recap("work", "daily")
    assert saved is True and n > 0
    assert svc.generate_scheduled_recap("work", "daily") == (False, 0)


def test_cli_recap_runs_with_and_without_ai(client, monkeypatch):
    _seed(client)
    import sys
    from typer.testing import CliRunner
    sys.modules.pop("cli.main", None)               # cli.main tiene l'engine importato: va riletto sul DB di questo test
    from cli.main import app
    llm = importlib.import_module("ai.llm")

    def down():
        raise llm.LLMUnavailable("Ollama non raggiungibile")
    monkeypatch.setattr(llm, "check_available", down)
    out = CliRunner().invoke(app, ["recap", "--ctx", "work"])
    assert out.exit_code == 0 and "senza elaborazione AI" in out.output and "analisi anomalie" in out.output


def test_recent_recap_preview_is_clean_text(client, monkeypatch):
    llm = importlib.import_module("ai.llm")
    monkeypatch.setattr(llm, "check_available", lambda: None)
    monkeypatch.setattr(llm, "stream", lambda prompt, **kw: iter(["**Recap** della giornata\n## ✅ Completato\n- chiusa l'analisi [N1]"]))
    _mk(client, content="x", status="done")
    client.post("/api/recap?ctx=work")
    html = client.get("/?ctx=work").text
    seg = html.split('class="recap-day-preview">')[1].split("</div>")[0]
    assert "**" not in seg and "##" not in seg and "\n" not in seg and "Recap della giornata" in seg
