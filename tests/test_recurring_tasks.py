from datetime import date, timedelta


def _d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def _mk(client, **kw):
    res = client.post("/api/notes?ctx=work", json={"content": "report", **kw})
    assert res.status_code == 201, res.text
    return res.json()


def test_completing_a_recurring_task_creates_the_next_one(client):
    n = _mk(client, content="report mensile", recurrence="weekly", due_date=_d(0), status="todo",
            cliente="DB", project="EVOGAR", priority="high", assignee="luca", start_date=_d(-2), followup_date=_d(-1))
    assert n["recurrence"] == "weekly" and n["recurrence_label"] == "ogni settimana"

    res = client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "done"})
    assert res.status_code == 200
    nxt = res.json()["next_occurrence"]
    assert nxt["id"] != n["id"] and nxt["status"] == "todo" and nxt["due_date"] == _d(7)
    assert (nxt["content"], nxt["cliente"], nxt["project"], nxt["priority"], nxt["assignee"]) == \
        ("report mensile", "DB", "EVOGAR", "high", "luca")
    assert nxt["start_date"] == _d(5) and nxt["followup_date"] == _d(6)       # durata e anticipo mantenuti
    assert nxt["recurrence"] == "weekly"                                      # la serie continua

    notes = [x for x in client.get(f"/api/notes?ctx=work&day={date.today().isoformat()}").json()]
    done = next(x for x in notes if x["id"] == n["id"])
    assert done["status"] == "done"                                           # l'istanza chiusa resta com'è


def test_no_duplicate_when_reopened_and_closed_again(client):
    n = _mk(client, content="timesheet", recurrence="weekly:4", due_date=_d(0), status="todo")
    first = client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "done"}).json()["next_occurrence"]
    client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "todo"})
    second = client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "done"}).json()["next_occurrence"]
    assert second["id"] == first["id"]                                        # riusa quella già aperta
    due = client.get("/api/hub/detail?ctx=work").json()["open"]
    assert [x["id"] for x in due] == [first["id"]]                            # una sola aperta: nessun doppione


def test_late_completion_skips_past_dates(client):
    n = _mk(client, content="1:1", recurrence="weekly", due_date=_d(-21), status="todo")
    nxt = client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "done"}).json()["next_occurrence"]
    assert date.fromisoformat(nxt["due_date"]) > date.today()
    assert (date.fromisoformat(nxt["due_date"]) - date.today()).days <= 7


def test_non_recurring_and_other_changes_do_not_spawn(client):
    plain = _mk(client, content="una tantum", status="todo", due_date=_d(1))
    assert "next_occurrence" not in client.patch(f"/api/notes/{plain['id']}?ctx=work", json={"status": "done"}).json()
    rec = _mk(client, content="ricorrente", recurrence="daily", status="todo", due_date=_d(0))
    assert "next_occurrence" not in client.patch(f"/api/notes/{rec['id']}?ctx=work", json={"priority": "high"}).json()
    assert "next_occurrence" not in client.patch(f"/api/notes/{rec['id']}?ctx=work", json={"status": "wip"}).json()
    # già "done" e ri-salvato come done: nessun secondo successore
    first = client.patch(f"/api/notes/{rec['id']}?ctx=work", json={"status": "done"}).json()
    assert "next_occurrence" in first
    assert "next_occurrence" not in client.patch(f"/api/notes/{rec['id']}?ctx=work", json={"status": "done"}).json()


def test_board_drag_to_done_spawns_next(client):
    n = _mk(client, content="backup mensile", recurrence="monthly", due_date=_d(0), status="wip")
    assert client.patch(f"/api/notes/{n['id']}/move?ctx=work", json={"status": "done", "column_ids": [n["id"]]}).status_code == 204
    board = client.get("/api/board?ctx=work").json()
    assert [x["content"] for x in board["todo"]] == ["backup mensile"]
    assert board["todo"][0]["due_date"] > _d(0)


def test_set_clear_and_validate_rule(client):
    n = _mk(client, content="x", status="todo")
    assert n["recurrence"] is None and n["recurrence_label"] == ""
    got = client.patch(f"/api/notes/{n['id']}?ctx=work", json={"recurrence": "every:2:weeks"}).json()
    assert got["recurrence"] == "every:2:weeks" and got["recurrence_label"] == "ogni 2 settimane"
    assert client.patch(f"/api/notes/{n['id']}?ctx=work", json={"content": "y"}).json()["recurrence"] == "every:2:weeks"
    assert client.patch(f"/api/notes/{n['id']}?ctx=work", json={"recurrence": ""}).json()["recurrence"] is None
    assert client.patch(f"/api/notes/{n['id']}?ctx=work", json={"recurrence": "ogni giorno"}).status_code == 400
    assert client.post("/api/notes?ctx=work", json={"content": "x", "recurrence": "boh"}).status_code == 400


def test_creating_without_date_uses_first_occurrence(client):
    n = _mk(client, content="standup", recurrence="weekdays", status="todo")
    assert n["due_date"] is not None and date.fromisoformat(n["due_date"]).weekday() < 5


def test_backup_json_keeps_recurrence(client):
    n = _mk(client, content="ricorrente", recurrence="monthend", due_date=_d(3), status="todo")
    body = client.get("/api/backup/json").json()
    assert next(x for x in body["notes"] if x["id"] == n["id"])["recurrence"] == "monthend"
    client.delete(f"/api/notes/{n['id']}?ctx=work")
    assert client.post("/api/restore/json", json=body).status_code == 200
    again = next(x for x in client.get(f"/api/notes?ctx=work&day={date.today().isoformat()}").json() if x["id"] == n["id"])
    assert again["recurrence"] == "monthend"
