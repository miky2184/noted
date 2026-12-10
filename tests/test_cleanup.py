import importlib
from datetime import date, datetime, timedelta, timezone


def _d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def _mk(client, idle_days=0, **kw):
    n = client.post("/api/notes?ctx=work", json={"content": "x", **kw}).json()
    if idle_days:                                   # rende il task "fermo": retrodata l'ultimo aggiornamento
        engine = importlib.import_module("db.engine")
        models = importlib.import_module("db.models")
        with engine.get_session() as s:
            row = s.get(models.Note, n["id"])
            row.updated_at = datetime.now(timezone.utc) - timedelta(days=idle_days, hours=1)
            s.add(row)
            s.commit()
    return n


def test_stale_lists_only_open_untouched_tasks_oldest_first(client):
    old = _mk(client, 20, content="fermo da 20", status="todo")
    mid = _mk(client, 9, content="fermo da 9", status="waiting")
    _mk(client, 3, content="toccato da poco", status="todo")                           # recente
    _mk(client, 30, content="già fatto", status="done")                                # chiuso
    _mk(client, 30, content="appunto senza stato")                                     # non è un task
    _mk(client, 30, content="verbale", tags="meeting")                                 # un meeting non è un task
    _mk(client, 15, content="messo da parte", status="waiting", followup_date=_d(5))   # sollecito futuro: non è fermo
    due = _mk(client, 15, content="sollecito scaduto", status="waiting", followup_date=_d(-1))   # va rivisto

    rows = client.get("/api/stale?ctx=work").json()
    assert [r["id"] for r in rows] == [old["id"], due["id"], mid["id"]]
    assert [r["idle_days"] for r in rows] == [20, 15, 9]
    assert client.get("/api/stale?ctx=work&days=30").json() == []                      # soglia più alta: nessuno
    assert len(client.get("/api/stale?ctx=work&days=2").json()) == 4                   # soglia più bassa: anche il recente
    assert client.get("/api/stale?ctx=home").json() == []
    assert client.get("/api/stale?ctx=work&days=0").status_code == 422


def test_viewing_the_stale_list_changes_nothing(client):
    a = _mk(client, 20, content="fermo", status="todo", cliente="DB")
    before = client.get("/api/stale?ctx=work").json()
    client.get("/api/stale?ctx=work")
    client.get("/api/overview?ctx=work")
    after = client.get("/api/stale?ctx=work").json()
    assert [r["id"] for r in before] == [r["id"] for r in after] == [a["id"]]
    assert after[0]["idle_days"] == 20 and after[0]["status"] == "todo"                # niente chiuso/eliminato/cambiato


def test_touch_marks_task_as_still_active(client):
    a = _mk(client, 20, content="fermo", status="todo")
    res = client.post(f"/api/notes/{a['id']}/touch?ctx=work")
    assert res.status_code == 200 and res.json()["content"] == "fermo" and res.json()["status"] == "todo"
    assert client.get("/api/stale?ctx=work").json() == []                              # esce dalla lista
    assert client.post("/api/notes/9999/touch?ctx=work").status_code == 404
    assert client.post(f"/api/notes/{a['id']}/touch?ctx=home").status_code == 404


def test_actions_from_the_cleanup_view_remove_the_task_from_the_list(client):
    snooze, close, update = (_mk(client, 20, content=c, status="todo") for c in ("rimanda", "chiudi", "aggiorna"))
    assert len(client.get("/api/stale?ctx=work").json()) == 3
    # rimanda = sollecito futuro → torna da solo in Oggi quando scade
    assert client.patch(f"/api/notes/{snooze['id']}?ctx=work", json={"followup_date": _d(7)}).status_code == 200
    # chiudi
    assert client.patch(f"/api/notes/{close['id']}?ctx=work", json={"status": "done"}).status_code == 200
    # aggiornamento nel diario
    assert client.post(f"/api/notes/{update['id']}/updates?ctx=work", json={"content": "sentito il cliente"}).status_code == 201
    assert client.get("/api/stale?ctx=work").json() == []


def test_overview_reports_total_stale_but_lists_ten(client):
    for i in range(12):
        _mk(client, 10 + i, content=f"fermo {i}", status="todo")
    ov = client.get("/api/overview?ctx=work").json()
    assert ov["stale_count"] == 12 and len(ov["stale"]) == 10
