from web.services.meeting import build_content, is_meeting, parse_meeting, summary


def test_build_and_parse_roundtrip():
    text = build_content("Kickoff Evogar", "Rossi; Bianchi, Verdi", "Si parte dal modulo utenze.\nServe l'accesso al DB.",
                         "- Partire dal modulo utenze\n* Rilascio a fine mese", "1. Inviare il piano @luca venerdì\n\n- Chiedere accessi !alta")
    assert text.startswith("# Kickoff Evogar\nPartecipanti: Rossi, Bianchi, Verdi\n")
    assert "## Decisioni\n- Partire dal modulo utenze\n- Rilascio a fine mese" in text
    p = parse_meeting(text)
    assert p == {
        "title": "Kickoff Evogar", "participants": ["Rossi", "Bianchi", "Verdi"],
        "notes": "Si parte dal modulo utenze.\nServe l'accesso al DB.",
        "decisions": ["Partire dal modulo utenze", "Rilascio a fine mese"],
        "actions": ["Inviare il piano @luca venerdì", "Chiedere accessi !alta"],
    }
    # ricostruire dal parse non cambia nulla (stabile dopo modifiche successive)
    assert build_content(p["title"], ", ".join(p["participants"]), p["notes"],
                         "\n".join(p["decisions"]), "\n".join(p["actions"])) == text


def test_empty_sections_are_omitted_and_defaults():
    assert build_content("  ", "", "", "", "") == "# Meeting\n"
    assert build_content("SAL", "", "solo appunti") == "# SAL\n\n## Appunti\nsolo appunti\n"
    p = parse_meeting("# SAL\n\n## Appunti\nsolo appunti\n")
    assert p["decisions"] == [] and p["actions"] == [] and p["participants"] == []


def test_parse_is_tolerant_to_hand_edited_content():
    p = parse_meeting("testo libero senza struttura\nseconda riga")
    assert p["title"] == "Meeting" and p["notes"] == "testo libero senza struttura\nseconda riga"
    p = parse_meeting("# Titolo\n## DECISIONI\n- una\n## azioni\n- due\n## Altro\nignorato")
    assert (p["decisions"], p["actions"]) == (["una"], ["due"])
    # un "Partecipanti:" dentro le sezioni non viene scambiato per l'intestazione
    p = parse_meeting("# T\n## Appunti\nPartecipanti: citati nel testo")
    assert p["participants"] == [] and "citati" in p["notes"]


def test_summary_and_tag():
    s = summary(build_content("T", "", "", "uno\ndue\ntre\nquattro", "a\nb"))
    assert (s["decision_count"], s["action_count"], s["decisions"]) == (4, 2, ["uno", "due", "tre"])
    assert is_meeting(["meeting", "x"]) and not is_meeting(["riunione"])


# ── API ────────────────────────────────────────────────────────────────────────
import importlib
from datetime import date, timedelta


def _meeting(client, title="Kickoff", decisions="", actions="", **kw):
    content = build_content(title, "Rossi", "appunti del meeting", decisions, actions)
    res = client.post("/api/notes?ctx=work", json={"content": content, "tags": "meeting", **kw})
    assert res.status_code == 201, res.text
    return res.json()


def test_meeting_summary_and_backdating(client):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    n = _meeting(client, decisions="Partire dal modulo utenze\nRilascio a fine mese", actions="Inviare piano",
                 cliente="DB", project="EVOGAR", created_on=yesterday)
    assert n["meeting"]["title"] == "Kickoff" and n["meeting"]["decision_count"] == 2 and n["meeting"]["action_count"] == 1
    assert n["created_at"][:10] == yesterday and n["status"] is None
    assert n["meeting"]["decisions"] == ["Partire dal modulo utenze", "Rilascio a fine mese"]
    plain = client.post("/api/notes?ctx=work", json={"content": "nota normale"}).json()
    assert plain["meeting"] is None


def test_meetings_are_hidden_from_notes_board_gantt_and_today(client):
    """I verbali stanno solo nella pagina Clienti (e in ricerca/"Chiedi"): non sporcano le altre viste."""
    today = date.today().isoformat()
    _meeting(client, "Kickoff", decisions="Una decisione", cliente="DB", project="EVOGAR")
    task = client.post("/api/notes?ctx=work", json={"content": "task vero", "cliente": "DB", "project": "EVOGAR", "status": "todo"}).json()
    note = client.post("/api/notes?ctx=work", json={"content": "appunto vero", "cliente": "DB", "project": "EVOGAR"}).json()

    listed = client.get(f"/api/notes?ctx=work&day={today}").json()
    assert {x["content"] for x in listed} == {"task vero", "appunto vero"}                    # niente verbale tra le note
    assert [x["id"] for x in client.get("/api/notes?ctx=work&tag=meeting").json()][:1]       # …a meno di chiederlo per tag
    board = client.get("/api/board?ctx=work").json()
    assert all("Kickoff" not in x["content"] for col in board.values() for x in col)
    activity = client.get("/api/notes/today-activity?ctx=work").json()
    assert all("Kickoff" not in x["content"] for bucket in activity.values() for x in bucket)
    overview = client.get("/api/overview?ctx=work").json()
    assert all("Kickoff" not in x["content"] for x in overview["recent"])
    gantt = client.get("/api/gantt?ctx=work").json()
    assert all("Kickoff" not in x["content"] for p in gantt["projects"] for x in p["notes"])
    assert {x["content"] for p in gantt["projects"] for x in p["notes"]} == {"task vero", "appunto vero"}
    # un progetto che ha SOLO meeting non fa nascere righe vuote nel Gantt
    _meeting(client, "Solo meeting", cliente="ZETA", project="SOLO MEETING")
    assert "SOLO MEETING" not in [p["name"] for p in client.get("/api/gantt?ctx=work").json()["projects"]]
    # ma restano ritrovabili
    assert [x["id"] for x in client.get("/api/search?ctx=work&q=Kickoff").json()]
    assert task["id"] and note["id"]


def test_meetings_listed_per_client_in_hub(client):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    _meeting(client, "Kickoff", decisions="a\nb", actions="x", cliente="DB", project="EVOGAR", created_on=yesterday)
    _meeting(client, "SAL", decisions="c", cliente="DB", project="EVOGAR")
    _meeting(client, "Altro cliente", cliente="BETA", project="FINOPS")
    _meeting(client, "Senza contesto")
    client.post("/api/notes?ctx=work", json={"content": "appunto", "cliente": "DB", "project": "EVOGAR"})

    d = client.get("/api/hub/detail?ctx=work&cliente=DB&project=EVOGAR").json()
    assert [(m["title"], m["decision_count"], m["action_count"]) for m in d["meetings"]] == [("SAL", 1, 0), ("Kickoff", 2, 1)]
    assert d["meetings"][1]["date"] == yesterday and d["meetings"][0]["project"] == "EVOGAR"
    assert [x["content"] for x in d["plain"]] == ["appunto"]               # i verbali non sono ripetuti tra gli appunti
    whole = client.get("/api/hub/detail?ctx=work&cliente=DB").json()
    assert len(whole["meetings"]) == 2
    # un meeting senza cliente/progetto è raggiungibile da "Senza cliente"
    idx = client.get("/api/hub?ctx=work").json()
    assert [c["cliente"] for c in idx] == ["DB", "BETA", None] or None in [c["cliente"] for c in idx]
    orphan = client.get("/api/hub/detail?ctx=work&no_cliente=true&no_project=true").json()
    assert [m["title"] for m in orphan["meetings"]] == ["Senza contesto"]


def test_recap_still_sees_meetings(client):
    from db.engine import get_session
    import db.crud as crud
    _meeting(client, "Kickoff", decisions="Una decisione")
    with get_session() as session:
        assert [n.content.splitlines()[0] for n in crud.get_notes_for_recap(session, ctx="work")] == ["# Kickoff"]


def test_decisions_registry_and_hub(client):
    _meeting(client, "Kickoff", decisions="Partire dal modulo utenze", cliente="DB", project="EVOGAR")
    _meeting(client, "SAL", decisions="Spostare il rilascio\nChiudere il punto 3", cliente="DB", project="EVOGAR")
    _meeting(client, "Altro", decisions="Decisione di un altro cliente", cliente="BETA", project="FINOPS")
    client.post("/api/notes?ctx=work", json={"content": "## Decisioni\n- finta decisione in nota senza tag", "project": "EVOGAR"})
    res = client.get("/api/decisions?ctx=work&cliente=DB&project=EVOGAR").json()
    assert [d["text"] for d in res] == ["Spostare il rilascio", "Chiudere il punto 3", "Partire dal modulo utenze"]
    assert res[0]["meeting"] == "SAL" and res[0]["project"] == "EVOGAR"
    assert len(client.get("/api/decisions?ctx=work").json()) == 4
    assert client.get("/api/decisions?ctx=home").json() == []
    hub = client.get("/api/hub/detail?ctx=work&cliente=DB&project=EVOGAR").json()
    assert [d["text"] for d in hub["decisions"]] == ["Spostare il rilascio", "Chiudere il punto 3", "Partire dal modulo utenze"]


def test_report_has_decisions_section_and_no_duplicate_notes(client):
    _meeting(client, "Kickoff", decisions="Partire dal modulo utenze", cliente="DB", project="EVOGAR")
    md = client.get("/api/hub/report?ctx=work&cliente=DB&project=EVOGAR").json()["markdown"]
    assert "## Decisioni prese\n- Partire dal modulo utenze *(" in md and "Kickoff)*" in md
    assert "## Appunti del periodo" not in md                      # il verbale non è ripetuto tra gli appunti semplici
    only = client.get("/api/hub/report?ctx=work&cliente=DB&project=EVOGAR&sections=done").json()["markdown"]
    assert "Decisioni prese" not in only


def test_meeting_is_found_by_ask(client, monkeypatch):
    llm = importlib.import_module("ai.llm")
    prompts = []
    monkeypatch.setattr(llm, "generate", lambda prompt, **kw: prompts.append(prompt) or "ok")
    _meeting(client, "Kickoff Evogar", decisions="Partire dal modulo utenze", cliente="DB", project="EVOGAR")
    res = client.post("/api/ask?ctx=work", json={"question": "cosa abbiamo deciso sul modulo utenze?"}).json()
    assert len(res["sources"]) == 1 and "Partire dal modulo utenze" in prompts[0]


def test_structure_endpoint_validates_llm_output(client, monkeypatch):
    llm = importlib.import_module("ai.llm")
    monkeypatch.setattr(llm, "generate_json", lambda *a, **kw: {
        "participants": ["Rossi", " Bianchi ", ""], "decisions": ["Partire dal modulo utenze"],
        "actions": "non una lista", "notes": "  resto degli appunti  "})
    res = client.post("/api/meeting/structure", json={"text": "rossi e bianchi: partiamo dal modulo utenze"})
    assert res.status_code == 200
    assert res.json() == {"participants": ["Rossi", "Bianchi"], "decisions": ["Partire dal modulo utenze"],
                          "actions": [], "notes": "resto degli appunti"}
    assert client.post("/api/meeting/structure", json={"text": "  "}).status_code == 400

    def down(*a, **kw):
        raise llm.LLMUnavailable("Ollama non raggiungibile. Avvialo con: ollama serve")
    monkeypatch.setattr(llm, "generate_json", down)
    assert client.post("/api/meeting/structure", json={"text": "x"}).status_code == 503


def test_meeting_endpoints_create_get_update(client):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    res = client.post("/api/meeting?ctx=work", json={
        "title": "SAL Evogar", "participants": "Rossi, Bianchi", "notes": "Documento: https://x.sharepoint.com/sal",
        "decisions": "Rilascio spostato\n- Chiudere il punto 3", "actions": "Inviare il piano @luca venerdì",
        "cliente": "db", "project": "evogar", "created_on": yesterday})
    assert res.status_code == 201
    n = res.json()
    assert n["tags"] == ["meeting"] and (n["cliente"], n["project"]) == ("DB", "EVOGAR") and n["status"] is None
    assert n["created_at"][:10] == yesterday
    assert n["meeting"]["decisions"] == ["Rilascio spostato", "Chiudere il punto 3"]
    # i link negli appunti finiscono nel raccoglitore, con cliente/progetto
    links = client.get("/api/links?ctx=work").json()
    assert [(l["url"], l["cliente"], l["project"]) for l in links] == [("https://x.sharepoint.com/sal", "DB", "EVOGAR")]

    got = client.get(f"/api/meeting/{n['id']}?ctx=work").json()
    assert got["meeting"]["participants"] == ["Rossi", "Bianchi"] and got["meeting"]["actions"] == ["Inviare il piano @luca venerdì"]

    upd = client.put(f"/api/meeting/{n['id']}?ctx=work", json={
        "title": "SAL Evogar (rev)", "participants": "Rossi", "notes": "nuovo testo",
        "decisions": "Solo una decisione", "actions": "", "cliente": "", "project": "FINOPS"}).json()
    assert upd["meeting"]["title"] == "SAL Evogar (rev)" and upd["meeting"]["action_count"] == 0
    assert (upd["cliente"], upd["project"]) == (None, "FINOPS") and upd["tags"] == ["meeting"]
    assert upd["created_at"][:10] == yesterday                       # la data del meeting non cambia


def test_meeting_validation_and_isolation(client):
    assert client.post("/api/meeting?ctx=work", json={}).status_code == 400
    n = client.post("/api/meeting?ctx=work", json={"title": "T", "notes": "x"}).json()
    assert client.get(f"/api/meeting/{n['id']}?ctx=home").status_code == 404
    assert client.put(f"/api/meeting/{n['id']}?ctx=home", json={"title": "x"}).status_code == 404
    plain = client.post("/api/notes?ctx=work", json={"content": "nota normale"}).json()
    assert client.get(f"/api/meeting/{plain['id']}?ctx=work").status_code == 404      # una nota normale non è un meeting
    assert client.put(f"/api/meeting/{plain['id']}?ctx=work", json={"title": "x"}).status_code == 404
