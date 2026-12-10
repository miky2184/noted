import importlib
import sqlite3
from datetime import date
from pathlib import Path


def _db_path():
    return Path(importlib.import_module("web.services.backup_service").database_path())


def test_only_five_statuses_are_accepted(client):
    from db.models import STATUSES
    assert STATUSES == ("todo", "wip", "waiting", "blocked", "done")
    for bad in ("backlog", "discuss", "boh"):
        assert client.post("/api/notes?ctx=work", json={"content": "x", "status": bad}).status_code == 422, bad
    n = client.post("/api/notes?ctx=work", json={"content": "x", "status": "todo"}).json()
    assert client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "discuss"}).status_code == 422
    assert client.patch(f"/api/notes/{n['id']}?ctx=work", json={"status": "wip"}).status_code == 200


def test_board_has_six_columns_and_move_validates_status(client):
    board = client.get("/api/board?ctx=work").json()
    assert list(board) == ["inbox", "todo", "wip", "waiting", "blocked", "done"]
    n = client.post("/api/notes?ctx=work", json={"content": "x", "status": "todo"}).json()
    assert client.patch(f"/api/notes/{n['id']}/move?ctx=work", json={"status": "backlog", "column_ids": [n["id"]]}).status_code == 400
    assert client.patch(f"/api/notes/{n['id']}/move?ctx=work", json={"status": "waiting", "column_ids": [n["id"]]}).status_code == 204
    assert client.patch(f"/api/notes/{n['id']}/move?ctx=work", json={"status": "inbox", "column_ids": [n["id"]]}).status_code == 204


def test_quick_add_no_longer_knows_the_removed_states():
    from web.services.quick_add import parse_quick
    r = parse_quick("preparare slide /backlog", date(2026, 11, 12), [], [])
    assert r["status"] is None and "/backlog" in r["content"]            # resta testo, non uno stato
    assert parse_quick("preparare slide /attesa", date(2026, 11, 12), [], [])["status"] == "waiting"


def test_migration_turns_legacy_statuses_into_todo_with_a_safety_copy(client):
    """Un database (es. da un vecchio backup) con note in backlog/discuss: dopo la migrazione sono "todo"."""
    from alembic import command
    from alembic.script import ScriptDirectory
    engine = importlib.import_module("db.engine")
    head = ScriptDirectory.from_config(engine._alembic_config()).get_current_head()
    n = client.post("/api/notes?ctx=work", json={"content": "vecchio backlog", "status": "todo"}).json()
    m = client.post("/api/notes?ctx=work", json={"content": "vecchio discuss", "status": "todo"}).json()
    k = client.post("/api/notes?ctx=work", json={"content": "in corso", "status": "wip"}).json()
    # un database "vecchio" davvero: schema riportato indietro con le migrazioni (non solo il numero di versione)
    command.downgrade(engine._alembic_config(), "20261115_0001")
    with sqlite3.connect(_db_path()) as conn:
        conn.execute("update note set status='backlog' where id=?", (n["id"],))
        conn.execute("update note set status='discuss' where id=?", (m["id"],))
    engine._run_migrations()
    with sqlite3.connect(_db_path()) as conn:
        rows = dict(conn.execute("select id, status from note").fetchall())
        version = conn.execute("select version_num from alembic_version").fetchone()[0]
    assert rows == {n["id"]: "todo", m["id"]: "todo", k["id"]: "wip"}               # le altre note non cambiano
    assert version == head
    copies = list((_db_path().parent / "backups").glob(f"noted_pre_migration_20261115_0001_to_{head}.db"))
    assert len(copies) == 1                                                       # copia di sicurezza fatta prima
    with sqlite3.connect(copies[0]) as conn:
        assert sorted(r[0] for r in conn.execute("select status from note")) == ["backlog", "discuss", "wip"]


def test_restoring_an_old_json_backup_maps_removed_statuses(client):
    n = client.post("/api/notes?ctx=work", json={"content": "x", "status": "todo"}).json()
    body = client.get("/api/backup/json").json()
    for note in body["notes"]:
        note["status"] = "discuss" if note["id"] == n["id"] else note["status"]
    assert client.post("/api/restore/json", json=body).status_code == 200
    restored = next(x for x in client.get(f"/api/notes?ctx=work&day={date.today().isoformat()}").json() if x["id"] == n["id"])
    assert restored["status"] == "todo"


def test_removed_states_do_not_break_ollama_enhance(client, monkeypatch):
    """Se il modello locale propone "backlog" non è un errore: vale "todo"."""
    ollama = importlib.import_module("web.routers.ollama")
    result = ollama._parse_enhanced_note('{"content": "x", "status": "BACKLOG"}', "x")
    assert result.status == "todo"
    assert ollama._parse_enhanced_note('{"content": "x", "status": "discuss"}', "x").status == "todo"
    assert ollama._parse_enhanced_note('{"content": "x", "status": "wip"}', "x").status == "wip"
