import importlib
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest


def _db_path():
    return Path(importlib.import_module("web.services.backup_service").database_path())


def _rows(path, sql="select content from note order by id"):
    with sqlite3.connect(path) as conn:
        return [r[0] for r in conn.execute(sql).fetchall()]


def test_snapshot_is_consistent_and_verified(client, tmp_path):
    from db.snapshot import create_snapshot
    client.post("/api/notes?ctx=work", json={"content": "scritta in WAL"})
    dest = tmp_path / "copia" / "x.db"
    size = create_snapshot(_db_path(), dest)
    assert size > 0 and _rows(dest) == ["scritta in WAL"]
    assert not list(dest.parent.glob("*.tmp*"))          # nessun residuo temporaneo
    assert [p.name for p in dest.parent.iterdir()] == ["x.db"]      # file unico: niente -wal/-shm
    with sqlite3.connect(dest) as conn:
        assert conn.execute("pragma journal_mode").fetchone()[0] == "delete"
    assert [p.name for p in dest.parent.iterdir()] == ["x.db"]      # nemmeno dopo averlo aperto


def test_snapshot_works_with_spaces_in_path(client, tmp_path):
    """Su macOS i dati stanno in 'Application Support': lo spazio non deve rompere l'URI."""
    from db.snapshot import create_snapshot
    import shutil
    spaced = tmp_path / "Application Support" / "noted"
    spaced.mkdir(parents=True)
    shutil.copy(_db_path(), spaced / "notes.db")
    assert create_snapshot(spaced / "notes.db", spaced / "backups" / "b.db") > 0


def test_run_now_creates_backup_and_reports_status(client):
    client.post("/api/notes?ctx=work", json={"content": "da salvare"})
    res = client.post("/api/backup/auto/run")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "created" and body["file"] == f"noted_auto_{date.today().isoformat()}.db"
    overview = client.get("/api/backup/auto").json()
    assert overview["last"]["ok"] is True and overview["last"]["file"] == body["file"]
    assert [b["name"] for b in overview["backups"]] == [body["file"]]
    assert _rows(Path(overview["directory"]) / body["file"]) == ["da salvare"]


def test_daily_backup_is_idempotent_and_rotates(client):
    svc = importlib.import_module("web.services.auto_backup")
    directory = svc.backup_dir()
    directory.mkdir(parents=True, exist_ok=True)
    today = date.today()
    for i in range(1, 20):                                   # 19 copie vecchie
        (directory / f"noted_auto_{(today - timedelta(days=i)).isoformat()}.db").write_bytes(b"x")
    (directory / "altro_file.db").write_bytes(b"non toccare")  # file estraneo

    first = svc.run_auto_backup(force=True)
    assert first["status"] == "created"
    names = sorted(p.name for p in directory.glob("noted_auto_*.db"))
    assert len(names) == 14 and names[-1] == f"noted_auto_{today.isoformat()}.db"
    assert (directory / "altro_file.db").exists()
    assert svc.run_auto_backup()["status"] == "skipped"       # già fatta oggi


def test_failed_backup_is_reported_not_raised(client, monkeypatch):
    svc = importlib.import_module("web.services.auto_backup")
    monkeypatch.setattr(svc.snapshot, "create_snapshot",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disco pieno")))
    assert svc.run_auto_backup(force=True) == {"status": "error", "error": "disco pieno"}
    last = client.get("/api/backup/auto").json()["last"]
    assert last["ok"] is False and "disco pieno" in last["error"]
    assert client.post("/api/backup/auto/run").status_code == 500


def test_download_db_contains_latest_writes(client, tmp_path):
    client.post("/api/notes?ctx=work", json={"content": "ultima modifica"})
    res = client.get("/api/backup/db")
    assert res.status_code == 200 and res.content.startswith(b"SQLite format 3")
    out = tmp_path / "scaricato.db"
    out.write_bytes(res.content)
    assert _rows(out) == ["ultima modifica"]


def test_snapshot_before_pending_migration(client):
    """Con migrazioni da applicare su un database esistente, prima si copia."""
    from alembic.script import ScriptDirectory
    engine = importlib.import_module("db.engine")
    head = ScriptDirectory.from_config(engine._alembic_config()).get_current_head()
    previous = ScriptDirectory.from_config(engine._alembic_config()).get_revision(head).down_revision
    with sqlite3.connect(_db_path()) as conn:                 # simula un DB un passo indietro
        conn.execute("update alembic_version set version_num = ?", (previous,))
    engine._snapshot_before_migration(engine._alembic_config())
    files = list((_db_path().parent / "backups").glob("noted_pre_migration_*.db"))
    assert [f.name for f in files] == [f"noted_pre_migration_{previous}_to_{head}.db"]
    assert _rows(files[0], "select version_num from alembic_version") == [previous]
    # a database già aggiornato non si copia di nuovo
    with sqlite3.connect(_db_path()) as conn:
        conn.execute("update alembic_version set version_num = ?", (head,))
    files[0].unlink()
    engine._snapshot_before_migration(engine._alembic_config())
    assert not list((_db_path().parent / "backups").glob("noted_pre_migration_*.db"))


def test_concurrent_backups_do_not_collide(client):
    """Ciclo orario + "Esegui ora" nello stesso istante: nessun errore, nessun residuo."""
    from concurrent.futures import ThreadPoolExecutor
    svc = importlib.import_module("web.services.auto_backup")
    client.post("/api/notes?ctx=work", json={"content": "x"})
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(lambda _: svc.run_auto_backup(force=True), range(8)))
    assert all(r["status"] == "created" for r in results), results
    assert [p.name for p in svc.backup_dir().iterdir()] == [f"noted_auto_{date.today().isoformat()}.db"]
