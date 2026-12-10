from datetime import date, timedelta


def _d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def _mk(client, **kw):
    res = client.post("/api/notes?ctx=work", json={"content": "x", **kw})
    assert res.status_code == 201
    return res.json()


def test_followup_roundtrip_and_clear(client):
    n = _mk(client, content="attendo Rossi", status="waiting", followup_date=_d(2))
    assert n["followup_date"] == _d(2)
    got = client.patch(f"/api/notes/{n['id']}?ctx=work", json={"followup_date": _d(5)}).json()
    assert got["followup_date"] == _d(5)
    assert client.patch(f"/api/notes/{n['id']}?ctx=work", json={"content": "solo testo"}).json()["followup_date"] == _d(5)
    assert client.patch(f"/api/notes/{n['id']}?ctx=work", json={"followup_date": ""}).json()["followup_date"] is None


def test_overview_followups_due(client):
    due = _mk(client, content="scaduto", status="waiting", followup_date=_d(-2))
    today = _mk(client, content="oggi", status="waiting", followup_date=_d(0))
    _mk(client, content="futuro", status="waiting", followup_date=_d(3))
    _mk(client, content="chiuso", status="done", followup_date=_d(-5))
    ov = client.get("/api/overview?ctx=work").json()
    assert [n["id"] for n in ov["followups"]] == [due["id"], today["id"]]      # dal più vecchio
    assert all("blockers" in n for n in ov["followups"])                        # arricchite per le card


def test_priorities_put_followups_first(client):
    _mk(client, content="scaduto da tempo", status="todo", due_date=_d(-4))
    _mk(client, content="attendo accessi", status="waiting", followup_date=_d(-1))
    a = client.post("/api/ask?ctx=work", json={"question": "quali sono le mie priorità?"}).json()["answer"]
    assert a.index("Da sollecitare") < a.index("Scaduti")
    assert "sollecito scaduto da 1 gg" in a


def test_json_backup_keeps_new_and_previously_dropped_fields(client):
    proj = client.post("/api/gantt/projects?ctx=work", json={"name": "ACME"}).json()
    stream = client.post("/api/gantt/streams?ctx=work", json={"project_id": proj["id"], "name": "S"}).json()
    client.post("/api/gantt/phases?ctx=work", json={"stream_id": stream["id"], "name": "F"})
    client.post("/api/gantt/clients?ctx=work", json={"name": "Cliente X"})
    mario = client.post("/api/team/people?ctx=work", json={"name": "Mario"}).json()
    client.post(f"/api/team/people/{mario['id']}/absences?ctx=work", json={"start_date": "2026-12-01", "end_date": "2026-12-05"})
    n = _mk(client, content="attendo", status="waiting", cliente="Cliente X", project="ACME",
            start_date="2026-11-01", followup_date=_d(2))

    backup = client.get("/api/backup/json")             # prima: AttributeError su Stream.note_id
    assert backup.status_code == 200
    body = backup.json()
    note = next(x for x in body["notes"] if x["id"] == n["id"])
    assert (note["cliente"], note["start_date"], note["followup_date"]) == ("Cliente X", "2026-11-01", _d(2))
    assert len(body["phases"]) == 1 and body["absences"] and body["clients"]

    client.delete(f"/api/notes/{n['id']}?ctx=work")
    assert client.post("/api/restore/json", json=body).status_code == 200
    again = next(x for x in client.get("/api/notes?ctx=work").json() if x["id"] == n["id"])
    assert (again["cliente"], again["start_date"], again["followup_date"]) == ("Cliente X", "2026-11-01", _d(2))
    gantt = client.get("/api/gantt?ctx=work").json()
    assert gantt["absences"][0]["person"] == "Mario"
