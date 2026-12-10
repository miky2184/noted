def _add(client, **kw):
    return client.post("/api/links?ctx=work", json=kw)


def test_manual_link_crud_and_search(client):
    a = _add(client, url="https://acme.sharepoint.com/doc1", title="Specifiche ingestion",
             cliente="ACME", project="DATA PLATFORM")
    assert a.status_code == 201 and a.json()["source"] == "SharePoint"
    _add(client, url="https://drive.google.com/file/d/1", title="Budget FinOps", cliente="BETA", project="FINOPS")
    _add(client, url="https://example.com/x", title="Zeta senza cliente")

    # ricerca su titolo, cliente, progetto e URL
    assert [l["title"] for l in client.get("/api/links?ctx=work&q=ingestion").json()] == ["SPECIFICHE INGESTION"]
    assert [l["title"] for l in client.get("/api/links?ctx=work&q=finops").json()] == ["BUDGET FINOPS"]
    assert len(client.get("/api/links?ctx=work&q=drive.google").json()) == 1
    assert client.get("/api/links?ctx=work&q=acme%20platform").json()[0]["title"] == "SPECIFICHE INGESTION"
    # filtro e ordinamento
    assert len(client.get("/api/links?ctx=work&cliente=beta").json()) == 1
    by_title = [l["title"] for l in client.get("/api/links?ctx=work&sort=title").json()]
    assert by_title == sorted(by_title, key=str.lower)
    by_cliente = [l["cliente"] for l in client.get("/api/links?ctx=work&sort=cliente").json()]
    assert by_cliente == ["ACME", "BETA", None]          # senza cliente in fondo

    # modifica, duplicato, isolamento contesto, eliminazione
    lid = a.json()["id"]
    assert client.patch(f"/api/links/{lid}?ctx=work", json={"title": "Nuovo"}).json()["title"] == "NUOVO"
    assert _add(client, url="https://acme.sharepoint.com/doc1").status_code == 409
    assert client.patch(f"/api/links/{lid}?ctx=home", json={"title": "x"}).status_code == 404
    assert client.get("/api/links?ctx=home").json() == []
    assert client.delete(f"/api/links/{lid}?ctx=work").status_code == 204
    assert client.delete(f"/api/links/{lid}?ctx=work").status_code == 404


def test_only_http_links_accepted(client):
    for bad in ("javascript:alert(1)", "ftp://x.y/z", "not a url", "https://"):
        assert _add(client, url=bad).status_code == 400, bad
    ok = client.patch("/api/links/1?ctx=work", json={"url": "javascript:alert(1)"})
    assert ok.status_code == 400


def test_links_detected_from_notes(client):
    note = client.post("/api/notes?ctx=work", json={
        "content": "Specifiche in https://acme.sharepoint.com/s/spec.docx, vedi anche https://1drv.ms/w/abc.",
        "cliente": "ACME", "project": "DATA PLATFORM"}).json()
    links = client.get("/api/links?ctx=work&sort=title").json()
    assert {l["url"] for l in links} == {"https://acme.sharepoint.com/s/spec.docx", "https://1drv.ms/w/abc"}
    assert all(l["cliente"] == "ACME" and l["project"] == "DATA PLATFORM" and l["note_id"] == note["id"] for l in links)
    assert links[0]["title"].startswith("SPECIFICHE IN")

    # modificare la nota con lo stesso URL non duplica; un nuovo URL viene aggiunto
    client.patch(f"/api/notes/{note['id']}?ctx=work",
                 json={"content": "Specifiche in https://acme.sharepoint.com/s/spec.docx e https://drive.google.com/d/9"})
    assert len(client.get("/api/links?ctx=work").json()) == 3
    # nota senza link: nessun effetto, e il salvataggio nota non fallisce
    assert client.post("/api/notes?ctx=work", json={"content": "niente url"}).status_code == 201
    assert len(client.get("/api/links?ctx=work").json()) == 3


def test_link_inherits_missing_client_but_never_overwrites(client):
    _add(client, url="https://example.com/a", title="Mio nome", cliente="MANUALE")
    client.post("/api/notes?ctx=work", json={"content": "ecco https://example.com/a",
                                             "cliente": "ALTRO", "project": "P1"})
    link = client.get("/api/links?ctx=work").json()[0]
    assert (link["title"], link["cliente"], link["project"]) == ("MIO NOME", "MANUALE", "P1")


def test_import_links_from_existing_notes_and_backup_roundtrip(client):
    client.post("/api/notes?ctx=work", json={"content": "vecchia nota https://example.com/old"})
    # i link creati alla scrittura vengono eliminati per simulare note pre-esistenti
    for l in client.get("/api/links?ctx=work").json():
        client.delete(f"/api/links/{l['id']}?ctx=work")
    assert client.post("/api/links/import-from-notes?ctx=work").json() == {"created": 1}
    assert client.post("/api/links/import-from-notes?ctx=work").json() == {"created": 0}

    backup = client.get("/api/backup/json").json()
    assert [l["url"] for l in backup["links"]] == ["https://example.com/old"]
    for l in client.get("/api/links?ctx=work").json():
        client.delete(f"/api/links/{l['id']}?ctx=work")
    assert client.post("/api/restore/json", json=backup).status_code == 200
    assert [l["url"] for l in client.get("/api/links?ctx=work").json()] == ["https://example.com/old"]


def test_link_titles_are_uppercase_everywhere(client):
    r = _add(client, url="https://example.com/a", title="Business Requirements è pronto")
    assert r.json()["title"] == "BUSINESS REQUIREMENTS È PRONTO"
    lid = r.json()["id"]
    assert client.patch(f"/api/links/{lid}?ctx=work", json={"title": "nuovo nome"}).json()["title"] == "NUOVO NOME"
    # titolo vuoto → provenienza, sempre maiuscola
    assert client.patch(f"/api/links/{lid}?ctx=work", json={"title": ""}).json()["title"] == "EXAMPLE.COM"
    assert _add(client, url="https://acme.sharepoint.com/x").json()["title"] == "SHAREPOINT"


def test_attach_link_to_note_and_detach(client):
    note = client.post("/api/notes?ctx=work", json={"content": "Compilare Business Requirements"}).json()
    lid = _add(client, url="https://acme.sharepoint.com/br.docx", title="Business Requirements").json()["id"]

    assert client.patch(f"/api/links/{lid}?ctx=work", json={"note_id": note["id"]}).json()["note_id"] == note["id"]
    listed = next(n for n in client.get("/api/notes?ctx=work").json() if n["id"] == note["id"])
    assert listed["links"] == [{"id": lid, "title": "BUSINESS REQUIREMENTS", "url": "https://acme.sharepoint.com/br.docx"}]

    # una nota che non esiste (o di un altro contesto) viene rifiutata; modificare altro non scollega
    assert client.patch(f"/api/links/{lid}?ctx=work", json={"note_id": 9999}).status_code == 404
    client.patch(f"/api/links/{lid}?ctx=work", json={"project": "P"})
    assert client.patch(f"/api/links/{lid}?ctx=work", json={"title": "x"}).json()["note_id"] == note["id"]

    assert client.patch(f"/api/links/{lid}?ctx=work", json={"note_id": None}).json()["note_id"] is None
    listed = next(n for n in client.get("/api/notes?ctx=work").json() if n["id"] == note["id"])
    assert listed["links"] == []


def test_deleting_note_keeps_its_links(client):
    note = client.post("/api/notes?ctx=work", json={"content": "da cancellare"}).json()
    lid = _add(client, url="https://example.com/keep", title="resta").json()["id"]
    client.patch(f"/api/links/{lid}?ctx=work", json={"note_id": note["id"]})
    assert client.delete(f"/api/notes/{note['id']}?ctx=work").status_code == 204
    kept = [l for l in client.get("/api/links?ctx=work").json() if l["id"] == lid]
    assert kept and kept[0]["note_id"] is None


def test_migration_uppercases_existing_link_titles(client):
    import importlib, sqlite3
    from alembic import command
    engine = importlib.import_module("db.engine")
    path = engine.engine.url.database
    command.downgrade(engine._alembic_config(), "20261117_0001")
    with sqlite3.connect(path) as conn:
        conn.execute("insert into link (url, title, context, created_at) values ('https://x.it/1','Verbale è pronto','work',CURRENT_TIMESTAMP)")
        conn.execute("insert into link (url, title, context, created_at) values ('https://x.it/2','GIÀ MAIUSCOLO','work',CURRENT_TIMESTAMP)")
    engine._run_migrations()
    with sqlite3.connect(path) as conn:
        titles = [t for (t,) in conn.execute("select title from link order by id")]
    assert titles == ["VERBALE È PRONTO", "GIÀ MAIUSCOLO"]
