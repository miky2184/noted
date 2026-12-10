import shutil
import sys
from pathlib import Path

import pytest


def _upload(client, name="hello.txt", data=b"ciao", project="ACME"):
    note = client.post("/api/notes?ctx=work", json={"content": "n", "project": project}).json()
    res = client.post(f"/api/notes/{note['id']}/docs", files={"file": (name, data, "text/plain")})
    assert res.status_code == 201
    return note, res.json()


def _trash(tmp_path):
    return tmp_path / "trash"


def test_delete_attached_doc_removes_file_to_trash(client, tmp_path):
    _, doc = _upload(client)
    fp = tmp_path / "docs" / doc["rel_path"]
    assert fp.is_file()
    res = client.delete(f"/api/docs/{doc['id']}?remove_file=true")
    assert res.status_code == 200 and res.json()["file_removed"] is True
    assert not fp.exists() and client.get("/api/docs?ctx=work").json() == []
    if sys.platform == "darwin":                                   # recuperabile dal Cestino
        assert res.json()["detail"] == "spostato nel Cestino"
        assert [p.read_bytes() for p in _trash(tmp_path).iterdir()] == [b"ciao"]


def test_delete_without_remove_file_keeps_the_file(client, tmp_path):
    _, doc = _upload(client)
    res = client.delete(f"/api/docs/{doc['id']}")
    assert res.status_code == 200 and res.json()["file_removed"] is False
    assert (tmp_path / "docs" / doc["rel_path"]).is_file()


def test_shared_file_is_not_removed_while_another_attachment_uses_it(client, tmp_path):
    _, doc = _upload(client)
    engine = __import__("importlib").import_module("db.engine")
    models = __import__("importlib").import_module("db.models")
    with engine.get_session() as s:                                # secondo allegato sullo stesso file
        s.add(models.Document(note_id=doc["note_id"], rel_path=doc["rel_path"], orig_name="copia.txt"))
        s.commit()
    res = client.delete(f"/api/docs/{doc['id']}?remove_file=true").json()
    assert res["file_removed"] is False and "altro allegato" in res["detail"]
    assert (tmp_path / "docs" / doc["rel_path"]).is_file()


def test_delete_already_missing_file_still_removes_the_record(client, tmp_path):
    _, doc = _upload(client)
    (tmp_path / "docs" / doc["rel_path"]).unlink()
    res = client.delete(f"/api/docs/{doc['id']}?remove_file=true").json()
    assert res["file_removed"] is False and "non era più" in res["detail"]
    assert client.get("/api/docs?ctx=work").json() == []
    assert client.delete("/api/docs/9999?remove_file=true").status_code == 404


def test_failure_to_remove_file_keeps_the_record(client, tmp_path, monkeypatch):
    docs_mod = __import__("importlib").import_module("web.routers.docs")
    _, doc = _upload(client)

    def boom(fp):
        raise PermissionError("negato")
    monkeypatch.setattr(docs_mod, "_discard_file", boom)
    res = client.delete(f"/api/docs/{doc['id']}?remove_file=true")
    assert res.status_code == 500 and "negato" in res.json()["detail"]
    assert len(client.get("/api/docs?ctx=work").json()) == 1       # l'allegato non sparisce a metà
    assert (tmp_path / "docs" / doc["rel_path"]).is_file()


def test_delete_and_open_folder_found_files_by_path(client, tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    (docs / "cliente").mkdir(parents=True, exist_ok=True)
    (docs / "cliente" / "specifiche.pdf").write_bytes(b"%PDF")
    docs_mod = __import__("importlib").import_module("web.routers.docs")
    opened = []
    monkeypatch.setattr(docs_mod, "open_path", lambda p: opened.append(Path(p)))

    assert client.post("/api/docs/open-path", json={"rel_path": "cliente/specifiche.pdf"}).json() == {"ok": True}
    assert opened == [docs / "cliente" / "specifiche.pdf"]
    assert client.post("/api/docs/open-path", json={"rel_path": "cliente/non-esiste.pdf"}).status_code == 404

    res = client.delete("/api/docs/by-path?rel_path=cliente/specifiche.pdf")
    assert res.status_code == 200 and res.json()["file_removed"] is True
    assert not (docs / "cliente" / "specifiche.pdf").exists()
    assert client.delete("/api/docs/by-path?rel_path=cliente/specifiche.pdf").status_code == 404
    assert client.get("/api/docs/folder-scan").json() == []


def test_path_traversal_is_refused_for_the_new_endpoints(client, tmp_path):
    canary = tmp_path / "fuori.txt"
    canary.write_text("non toccare")
    (tmp_path / "docs").mkdir(exist_ok=True)
    for rel in ("../fuori.txt", "../../etc/hosts", "/etc/hosts"):
        assert client.delete("/api/docs/by-path", params={"rel_path": rel}).status_code == 403, rel
        assert client.post("/api/docs/open-path", json={"rel_path": rel}).status_code == 403, rel
    assert canary.read_text() == "non toccare"
