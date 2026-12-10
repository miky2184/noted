import importlib
from datetime import date, timedelta


def _d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def _mk(client, **kw):
    res = client.post("/api/notes?ctx=work", json={"content": "x", **kw})
    assert res.status_code == 201, res.text
    return res.json()


def _upd(client, note_id, text, ctx="work"):
    return client.post(f"/api/notes/{note_id}/updates?ctx={ctx}", json={"content": text})


def test_add_list_edit_delete_updates_and_summary(client):
    n = _mk(client, content="fatturazione personale per Stefania Bossi", status="todo")
    assert n["update_count"] == 0 and n["last_update"] is None

    first = _upd(client, n["id"], "in attesa esecuzione AMS")
    assert first.status_code == 201
    body = first.json()
    assert body["update"]["content"] == "in attesa esecuzione AMS" and body["changes"] == []
    assert body["note"]["update_count"] == 1 and body["note"]["last_update"] == "in attesa esecuzione AMS"
    assert body["note"]["content"] == "fatturazione personale per Stefania Bossi"      # il testo del task non cambia

    _upd(client, n["id"], "chiedere conferma a Stefania della corretta estrazione")
    listed = client.get(f"/api/notes/{n['id']}/updates?ctx=work").json()
    assert [u["content"] for u in listed] == ["chiedere conferma a Stefania della corretta estrazione",
                                              "in attesa esecuzione AMS"]             # dal più recente
    # il riepilogo compare su ogni lista di note
    card = next(x for x in client.get(f"/api/notes?ctx=work&day={date.today().isoformat()}").json() if x["id"] == n["id"])
    assert (card["update_count"], card["last_update"]) == (2, "chiedere conferma a Stefania della corretta estrazione")
    board = client.get("/api/board?ctx=work").json()
    assert board["todo"][0]["last_update"].startswith("chiedere conferma")

    uid = listed[0]["id"]
    assert client.patch(f"/api/updates/{uid}?ctx=work", json={"content": "chiedere conferma (corretto)"}).json()["last_update"] \
        == "chiedere conferma (corretto)"
    after_delete = client.delete(f"/api/updates/{uid}?ctx=work").json()
    assert after_delete["update_count"] == 1 and after_delete["last_update"] == "in attesa esecuzione AMS"
    last = client.delete(f"/api/updates/{listed[1]['id']}?ctx=work").json()
    assert last["update_count"] == 0 and last["last_update"] is None


def test_update_commands_change_status_and_followup(client):
    """Il caso reale: l'AMS ha eseguito → in corso, e sollecito al prossimo SAL."""
    n = _mk(client, content="fatturazione personale", status="waiting")
    res = _upd(client, n["id"], "/wip sollecito 18/11 chiedere conferma a Stefania della corretta estrazione").json()
    assert res["changes"] == ["stato: in corso", "sollecito: 18/11/%d" % date.today().year] or res["changes"][0] == "stato: in corso"
    assert res["note"]["status"] == "wip" and res["note"]["followup_date"].endswith("-11-18")
    assert res["update"]["content"] == "chiedere conferma a Stefania della corretta estrazione"
    # senza comandi nulla cambia, anche se il testo contiene date o stati
    res = _upd(client, n["id"], "risponde domani, il lavoro è in corso").json()
    assert res["note"]["status"] == "wip" and res["note"]["due_date"] is None
    assert res["note"]["followup_date"].endswith("-11-18")


def test_done_update_on_recurring_task_spawns_next(client):
    n = _mk(client, content="report", status="wip", recurrence="weekly", due_date=_d(0))
    res = _upd(client, n["id"], "/fatto consegnato al cliente").json()
    assert res["note"]["status"] == "done" and res["next_occurrence"]["due_date"] == _d(7)


def test_validation_context_isolation_and_cascade(client):
    n = _mk(client, content="x", status="todo")
    assert _upd(client, n["id"], "   ").status_code == 400
    assert _upd(client, 9999, "ciao").status_code == 404
    assert _upd(client, n["id"], "ciao", ctx="home").status_code == 404                  # altro contesto
    u = _upd(client, n["id"], "ciao").json()["update"]
    assert client.patch(f"/api/updates/{u['id']}?ctx=home", json={"content": "x"}).status_code == 404
    assert client.delete(f"/api/updates/{u['id']}?ctx=home").status_code == 404
    assert client.delete(f"/api/notes/{n['id']}?ctx=work").status_code == 204             # i suoi aggiornamenti spariscono con lui
    assert client.get(f"/api/notes/{n['id']}/updates?ctx=work").status_code == 404


def test_search_and_ask_find_text_that_only_lives_in_updates(client, monkeypatch):
    llm = importlib.import_module("ai.llm")
    prompts = []
    monkeypatch.setattr(llm, "generate", lambda prompt, **kw: prompts.append(prompt) or "ok")
    n = _mk(client, content="fatturazione personale", cliente="DB", project="MONITORING TOOL", status="wip")
    _mk(client, content="altro task non correlato", status="wip")
    _upd(client, n["id"], "in attesa esecuzione AMS")

    assert [x["id"] for x in client.get("/api/search?ctx=work&q=esecuzione AMS").json()] == [n["id"]]
    res = client.post("/api/ask?ctx=work", json={"question": "cosa devo ancora ricevere dall'AMS?"}).json()
    assert [s["id"] for s in res["sources"]] == [n["id"]]
    assert "Aggiornamenti (dal più recente):" in prompts[0] and "in attesa esecuzione AMS" in prompts[0]
    # limitato a un progetto diverso: non lo trova
    other = client.post("/api/ask?ctx=work", json={"question": "esecuzione AMS", "project": "FINOPS"}).json()
    assert other["sources"] == []


def test_report_includes_last_update_and_can_exclude_it(client):
    n = _mk(client, content="fatturazione personale", cliente="DB", project="EVOGAR", status="wip")
    _upd(client, n["id"], "in attesa esecuzione AMS")
    _upd(client, n["id"], "chiedere conferma a Stefania")
    md = client.get("/api/hub/report?ctx=work&cliente=DB&project=EVOGAR").json()["markdown"]
    assert "- fatturazione personale — aggiornamento del " in md and ": chiedere conferma a Stefania" in md
    assert "in attesa esecuzione AMS" not in md                                           # solo l'ultimo
    off = client.get("/api/hub/report?ctx=work&cliente=DB&project=EVOGAR&updates=false").json()["markdown"]
    assert "aggiornamento" not in off


def test_json_backup_roundtrip_keeps_updates(client):
    n = _mk(client, content="task", status="wip")
    _upd(client, n["id"], "primo")
    _upd(client, n["id"], "secondo")
    body = client.get("/api/backup/json").json()
    assert [u["content"] for u in body["note_updates"]] == ["primo", "secondo"]
    client.delete(f"/api/notes/{n['id']}?ctx=work")
    assert client.post("/api/restore/json", json=body).status_code == 200
    restored = next(x for x in client.get(f"/api/notes?ctx=work&day={date.today().isoformat()}").json() if x["id"] == n["id"])
    assert (restored["update_count"], restored["last_update"]) == (2, "secondo")
    assert [u["content"] for u in client.get(f"/api/notes/{n['id']}/updates?ctx=work").json()] == ["secondo", "primo"]
