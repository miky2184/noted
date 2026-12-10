import importlib
from datetime import date, timedelta


def _d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def _mk(client, ctx="work", **kw):
    res = client.post(f"/api/notes?ctx={ctx}", json={"content": "x", **kw})
    assert res.status_code == 201
    return res.json()


def _seed(client):
    a = _mk(client, content="verificare utenze", cliente="DB", project="EVOGAR", status="todo", due_date=_d(-1))
    b = _mk(client, content="architettura", cliente="DB", project="EVOGAR", status="wip")
    c = _mk(client, content="attendo accessi", cliente="DB", project="EVOGAR", status="waiting", followup_date=_d(0))
    d = _mk(client, content="chiuso", cliente="DB", project="EVOGAR", status="done")
    e = _mk(client, content="verbale riunione", cliente="DB", project="EVOGAR")           # appunto
    f = _mk(client, content="altro progetto", cliente="DB", project="MONITORING TOOL", status="todo")
    g = _mk(client, content="budget FinOps", cliente="BETA", project="FINOPS", status="todo")
    h = _mk(client, content="lavoro senza cliente", project="INTERNO", status="todo")
    i = _mk(client, content="nota senza contesto", status="todo")                          # non appartiene a nessuno
    return dict(a=a, b=b, c=c, d=d, e=e, f=f, g=g, h=h, i=i)


def test_hub_index_counts_and_order(client):
    _seed(client)
    idx = client.get("/api/hub?ctx=work").json()
    assert [c["cliente"] for c in idx] == ["DB", "BETA", None]            # più lavoro aperto prima, "senza cliente" in fondo
    db = idx[0]
    assert (db["open"], db["overdue"], db["followups"]) == (4, 1, 1)
    evogar = next(p for p in db["projects"] if p["project"] == "EVOGAR")
    assert (evogar["open"], evogar["overdue"], evogar["followups"], evogar["done"]) == (3, 1, 1, 1)
    assert [p["project"] for p in db["projects"]] == ["EVOGAR", "MONITORING TOOL"]
    assert [p["project"] for p in idx[2]["projects"]] == ["INTERNO"]
    assert client.get("/api/hub?ctx=home").json() == []                    # isolamento per contesto


def test_hub_index_includes_gantt_clients_without_notes(client):
    client.post("/api/gantt/clients?ctx=work", json={"name": "Vuoto SpA"})
    idx = client.get("/api/hub?ctx=work").json()
    assert [(c["cliente"], c["open"], c["projects"]) for c in idx] == [("Vuoto SpA", 0, [])]


def test_hub_detail_for_project(client):
    ids = _seed(client)
    client.post("/api/links?ctx=work", json={"url": "https://x.sharepoint.com/a", "title": "Specifiche",
                                             "cliente": "DB", "project": "EVOGAR"})
    client.post("/api/links?ctx=work", json={"url": "https://x.sharepoint.com/b", "title": "Altro",
                                             "cliente": "DB", "project": "MONITORING TOOL"})
    r = client.get("/api/hub/detail?ctx=work&cliente=db&project=evogar").json()      # senza maiuscole
    assert [n["id"] for n in r["open"]] == [ids["c"]["id"], ids["a"]["id"], ids["b"]["id"]]
    assert [n["band"] for n in r["open"]] == [0, 1, 4]                               # sollecito, scaduto, in corso
    assert r["labels"][0].endswith("Da sollecitare")
    assert [n["id"] for n in r["done"]] == [ids["d"]["id"]]
    assert [n["id"] for n in r["plain"]] == [ids["e"]["id"]]
    assert [l["title"] for l in r["links"]] == ["SPECIFICHE"]
    assert r["stats"] == {"open": 3, "done": 1, "overdue": 1, "waiting": 1, "followups": 1, "next_due": None}
    assert all("blockers" in n and "docs" in n for n in r["open"])


def test_hub_detail_whole_client_and_no_client(client):
    _seed(client)
    r = client.get("/api/hub/detail?ctx=work&cliente=DB").json()
    assert r["stats"]["open"] == 4
    r = client.get("/api/hub/detail?ctx=work&no_cliente=true").json()
    assert [n["content"] for n in r["open"]] == ["lavoro senza cliente", "nota senza contesto"] \
        or {n["content"] for n in r["open"]} == {"lavoro senza cliente", "nota senza contesto"}
    r = client.get("/api/hub/detail?ctx=work&no_cliente=true&no_project=true").json()
    assert [n["content"] for n in r["open"]] == ["nota senza contesto"]


def test_ask_can_be_scoped_to_project(client, monkeypatch):
    llm = importlib.import_module("ai.llm")
    prompts = []
    monkeypatch.setattr(llm, "generate", lambda prompt, **kw: prompts.append(prompt) or "ok")
    _mk(client, content="decisione sul rilascio per Evogar", cliente="DB", project="EVOGAR")
    _mk(client, content="decisione sul rilascio per Finops", cliente="BETA", project="FINOPS")

    res = client.post("/api/ask?ctx=work", json={"question": "cosa abbiamo deciso sul rilascio?",
                                                  "cliente": "DB", "project": "EVOGAR"}).json()
    assert [s["content"] for s in res["sources"]] == ["decisione sul rilascio per Evogar"]
    assert "Finops" not in prompts[0]
    unscoped = client.post("/api/ask?ctx=work", json={"question": "cosa abbiamo deciso sul rilascio?"}).json()
    assert len(unscoped["sources"]) == 2

    # priorità limitate al progetto
    _mk(client, content="task evogar", cliente="DB", project="EVOGAR", status="todo")
    _mk(client, content="task finops", cliente="BETA", project="FINOPS", status="todo")
    r = client.post("/api/ask?ctx=work", json={"question": "quali sono le priorità?", "project": "FINOPS"}).json()
    assert "task finops" in r["answer"] and "task evogar" not in r["answer"]
