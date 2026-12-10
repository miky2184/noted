import importlib
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

TODAY = date.today()


def _d(n):
    return (TODAY + timedelta(days=n)).isoformat()


def _db_path():
    return Path(importlib.import_module("web.services.backup_service").database_path())


def _person(client, name="Mario", ctx="work", **kw):
    res = client.post(f"/api/team/people?ctx={ctx}", json={"name": name, **kw})
    assert res.status_code == 201, res.text
    return res.json()


def _project(client, name="EVOGAR", cliente="CREDEM", ctx="work"):
    client.post(f"/api/notes?ctx={ctx}", json={"content": "x", "cliente": cliente, "project": name, "status": "todo"})
    return next(p for p in client.get(f"/api/gantt?ctx={ctx}").json()["projects"] if p["name"] == name)


def _absence(client, person_id, start, end, description=None, ctx="work"):
    res = client.post(f"/api/team/people/{person_id}/absences?ctx={ctx}",
                      json={"start_date": start, "end_date": end, "description": description})
    assert res.status_code == 201, res.text
    return res.json()


def test_people_crud_colors_and_validation(client):
    from db.team import PALETTE
    a, b = _person(client, "Io", all_projects=True), _person(client, "Mario")
    assert a["color"] == PALETTE[0] and b["color"] == PALETTE[1]            # tinte diverse, dalla tavolozza sobria
    assert a["all_projects"] is True and b["all_projects"] is False and b["project_ids"] == []
    assert client.post("/api/team/people?ctx=work", json={"name": "mario"}).status_code == 400      # nome già usato (senza maiuscole)
    assert client.post("/api/team/people?ctx=work", json={"name": "  "}).status_code == 400
    assert client.post("/api/team/people?ctx=work", json={"name": "X", "color": "rosso"}).status_code == 400
    assert client.post("/api/team/people?ctx=home", json={"name": "Mario"}).status_code == 201       # altro contesto: ok

    upd = client.patch(f"/api/team/people/{b['id']}?ctx=work", json={"name": "Mario R.", "color": "#7da66a", "all_projects": True}).json()
    assert (upd["name"], upd["color"], upd["all_projects"]) == ("Mario R.", "#7da66a", True)
    assert client.patch(f"/api/team/people/{b['id']}?ctx=work", json={"name": "Io"}).status_code == 400
    assert client.patch(f"/api/team/people/{b['id']}?ctx=home", json={"name": "Z"}).status_code == 404

    team = client.get("/api/team?ctx=work").json()
    assert [p["name"] for p in team["people"]] == ["Io", "Mario R."] and team["palette"][0] == PALETTE[0]
    assert client.delete(f"/api/team/people/{b['id']}?ctx=home").status_code == 404
    assert client.delete(f"/api/team/people/{b['id']}?ctx=work").status_code == 204
    assert [p["name"] for p in client.get("/api/team?ctx=work").json()["people"]] == ["Io"]


def test_assign_projects_replace_and_validate(client):
    evogar, finops = _project(client, "EVOGAR"), _project(client, "FINOPS")
    mario = _person(client, "Mario")
    url = f"/api/team/people/{mario['id']}/projects?ctx=work"
    assert client.put(url, json={"project_ids": [finops["id"], evogar["id"], evogar["id"]]}).json() == {"project_ids": sorted([evogar["id"], finops["id"]])}
    assert client.put(url, json={"project_ids": [finops["id"]]}).json() == {"project_ids": [finops["id"]]}      # sostituisce
    assert client.put(url, json={"project_ids": []}).json() == {"project_ids": []}
    assert client.put(url, json={"project_ids": [9999]}).status_code == 400
    other = _project(client, "ALTRO", "ZETA", ctx="home")
    assert client.put(url, json={"project_ids": [other["id"]]}).status_code == 400                          # progetto di un altro contesto
    assert client.put(f"/api/team/people/{mario['id']}/projects?ctx=home", json={"project_ids": []}).status_code == 404
    client.put(url, json={"project_ids": [evogar["id"]]})
    team = client.get("/api/team?ctx=work").json()
    assert team["people"][0]["project_ids"] == [evogar["id"]]
    assert {(p["name"], p["cliente"]) for p in team["projects"]} == {("EVOGAR", "CREDEM"), ("FINOPS", "CREDEM")}


def test_absences_crud_and_validation(client):
    mario = _person(client, "Mario")
    a = _absence(client, mario["id"], "2026-12-01", "2026-12-05", "ferie")
    assert (a["description"], a["start_date"], a["end_date"]) == ("ferie", "2026-12-01", "2026-12-05")
    assert client.post(f"/api/team/people/{mario['id']}/absences?ctx=work", json={"start_date": "2026-12-05", "end_date": "2026-12-01"}).status_code == 400
    assert client.post(f"/api/team/people/{mario['id']}/absences?ctx=work", json={"start_date": "boh"}).status_code == 400
    assert client.post(f"/api/team/people/{mario['id']}/absences?ctx=home", json={"start_date": "2026-12-01"}).status_code == 404
    one_day = _absence(client, mario["id"], "2026-12-10", "2026-12-10")                  # un solo giorno: la fine è facoltativa
    assert one_day["end_date"] == "2026-12-10" and one_day["description"] is None
    upd = client.patch(f"/api/team/absences/{a['id']}?ctx=work", json={"end_date": "2026-12-06", "description": "ferie di Natale"}).json()
    assert (upd["end_date"], upd["description"], upd["start_date"]) == ("2026-12-06", "ferie di Natale", "2026-12-01")
    assert client.patch(f"/api/team/absences/{a['id']}?ctx=work", json={"end_date": "2026-11-01"}).status_code == 400
    assert client.patch(f"/api/team/absences/{a['id']}?ctx=home", json={"description": "x"}).status_code == 404
    listed = client.get("/api/team?ctx=work").json()["people"][0]["absences"]
    assert [x["start_date"] for x in listed] == ["2026-12-01", "2026-12-10"]
    assert client.delete(f"/api/team/absences/{a['id']}?ctx=home").status_code == 404
    assert client.delete(f"/api/team/absences/{a['id']}?ctx=work").status_code == 204
    assert client.delete(f"/api/team/absences/{a['id']}?ctx=work").status_code == 404


def test_deleting_a_person_removes_their_absences_and_assignments(client):
    evogar = _project(client)
    mario = _person(client, "Mario")
    client.put(f"/api/team/people/{mario['id']}/projects?ctx=work", json={"project_ids": [evogar["id"]]})
    _absence(client, mario["id"], "2026-12-01", "2026-12-02")
    assert len(client.get("/api/gantt?ctx=work").json()["absences"]) == 1
    client.delete(f"/api/team/people/{mario['id']}?ctx=work")
    assert client.get("/api/gantt?ctx=work").json()["absences"] == []
    with sqlite3.connect(_db_path()) as conn:
        assert conn.execute("select count(*) from absence").fetchone()[0] == 0
        assert conn.execute("select count(*) from personproject").fetchone()[0] == 0


def test_gantt_payload_says_which_projects_each_absence_covers(client):
    evogar, finops = _project(client, "EVOGAR"), _project(client, "FINOPS")
    me = _person(client, "Io", all_projects=True)
    mario = _person(client, "Mario")
    client.put(f"/api/team/people/{mario['id']}/projects?ctx=work", json={"project_ids": [evogar["id"]]})
    _absence(client, me["id"], "2026-12-01", "2026-12-02", "natale")
    _absence(client, mario["id"], "2026-12-03", "2026-12-04", "ferie")
    by_person = {a["person"]: a for a in client.get("/api/gantt?ctx=work").json()["absences"]}
    assert by_person["Io"]["project_ids"] is None                                       # su tutti i progetti, anche futuri
    assert by_person["Mario"]["project_ids"] == [evogar["id"]]                          # solo il suo
    assert by_person["Mario"]["color"] != by_person["Io"]["color"] and by_person["Mario"]["description"] == "ferie"
    # una persona senza progetti non colora nessun progetto
    luca = _person(client, "Luca")
    _absence(client, luca["id"], "2026-12-05", "2026-12-06")
    assert {a["person"]: a["project_ids"] for a in client.get("/api/gantt?ctx=work").json()["absences"]}["Luca"] == []
    assert finops["id"]


def test_warnings_when_assignee_is_absent_on_the_due_day(client):
    from db import team
    engine = importlib.import_module("db.engine")
    mario = _person(client, "Mario")
    _absence(client, mario["id"], "2026-12-01", "2026-12-05", "ferie")
    with engine.get_session() as s:
        w = team.absence_warnings(s, "work", ["mario"], [date(2026, 12, 3)])
        assert w == ["Mario è assente dal 01/12 al 05/12 (ferie)"]
        assert team.absence_warnings(s, "work", ["mario"], [date(2026, 12, 6)]) == []              # il giorno dopo non c'è conflitto
        assert team.absence_warnings(s, "work", ["mario"], [None, date(2026, 12, 5)]) == w          # basta uno dei giorni (inizio/scadenza)
        assert team.absence_warnings(s, "work", ["sconosciuto"], [date(2026, 12, 3)]) == []
        assert team.absence_warnings(s, "home", ["mario"], [date(2026, 12, 3)]) == []
        assert team.absence_warnings(s, "work", [], [date(2026, 12, 3)]) == []


def test_absent_overview_and_project_scope(client):
    from db import team
    engine = importlib.import_module("db.engine")
    evogar, finops = _project(client, "EVOGAR"), _project(client, "FINOPS", "BETA")
    me, mario, luca = _person(client, "Io", all_projects=True), _person(client, "Mario"), _person(client, "Luca")
    client.put(f"/api/team/people/{mario['id']}/projects?ctx=work", json={"project_ids": [evogar["id"]]})
    client.put(f"/api/team/people/{luca['id']}/projects?ctx=work", json={"project_ids": [finops["id"]]})
    _absence(client, mario["id"], _d(-1), _d(2), "ferie")           # in corso
    _absence(client, luca["id"], _d(3), _d(4), "trasferta")         # tra 3 giorni
    _absence(client, luca["id"], _d(20), _d(21), "troppo lontana")  # fuori orizzonte
    _absence(client, me["id"], _d(-10), _d(-8))                     # passata
    with engine.get_session() as s:
        ov = team.absent_overview(s, "work")
        assert [(r["person"], r["now"]) for r in ov] == [("Mario", True), ("Luca", False)]
        evo = team.absences_for_project_scope(s, "work", "CREDEM", "EVOGAR")
        assert [r["person"] for r in evo] == ["Mario"]              # Luca lavora su un altro progetto
        assert [r["person"] for r in team.absences_for_project_scope(s, "work", "BETA", "FINOPS")] == ["Luca", "Luca"]
        assert [r["person"] for r in team.absences_for_project_scope(s, "work", "CREDEM", None)] == ["Mario"]   # tutto il cliente


def test_migration_splits_legacy_absence_text_into_person_and_description(client):
    """I tuoi dati veri: "michele.micunco - zurigo" → persona michele.micunco + descrizione "zurigo"."""
    from alembic import command
    engine = importlib.import_module("db.engine")
    command.downgrade(engine._alembic_config(), "20261116_0001")            # schema precedente al Team
    with sqlite3.connect(_db_path()) as conn:
        conn.executemany(
            "insert into absence (person, start_date, end_date, color, context, created_at) values (?,?,?,?,?,CURRENT_TIMESTAMP)",
            [("michele.micunco - natale", "2026-12-23", "2027-01-07", "#818cf8", "default"),
             ("michele.micunco - zurigo", "2026-11-25", "2026-11-27", "#818cf8", "default"),
             ("Anna - ferie", "2026-12-01", "2026-12-04", None, "work"),
             ("Luca", "2026-12-02", "2026-12-03", None, "work")])
    engine._run_migrations()
    with sqlite3.connect(_db_path()) as conn:
        people = conn.execute("select name, all_projects, context from person order by id").fetchall()
        absences = conn.execute("select a.person, p.name, a.description from absence a join person p on p.id=a.person_id order by a.id").fetchall()
        legacy_kept = conn.execute("select person, color from absence order by id").fetchall()
    assert people == [("michele.micunco", 1, "default"), ("Anna", 0, "work"), ("Luca", 0, "work")]    # una sola persona nel contesto: su tutti i progetti
    assert [(n, d) for _, n, d in absences] == [("michele.micunco", "natale"), ("michele.micunco", "zurigo"), ("Anna", "ferie"), ("Luca", None)]
    assert legacy_kept[0] == ("michele.micunco - natale", "#818cf8")                                   # colonne storiche intatte
    # il Gantt le mostra, con descrizione e progetti "tutti" per chi lavora su tutto
    payload = client.get("/api/gantt?ctx=default").json()["absences"]
    assert [(a["person"], a["description"], a["project_ids"]) for a in payload] == [
        ("michele.micunco", "zurigo", None), ("michele.micunco", "natale", None)]


def test_json_backup_roundtrip_and_old_backup_compatibility(client):
    evogar = _project(client)
    mario = _person(client, "Mario")
    client.put(f"/api/team/people/{mario['id']}/projects?ctx=work", json={"project_ids": [evogar["id"]]})
    _absence(client, mario["id"], "2026-12-01", "2026-12-02", "ferie")
    body = client.get("/api/backup/json").json()
    assert [p["name"] for p in body["people"]] == ["Mario"] and body["person_projects"][0]["project_id"] == evogar["id"]
    assert body["absences"][0]["description"] == "ferie"
    client.delete(f"/api/team/people/{mario['id']}?ctx=work")
    assert client.post("/api/restore/json", json=body).status_code == 200
    team = client.get("/api/team?ctx=work").json()
    assert team["people"][0]["name"] == "Mario" and team["people"][0]["project_ids"] == [evogar["id"]]
    assert team["people"][0]["absences"][0]["description"] == "ferie"

    # backup di prima del Team: assenze solo con testo → le persone vengono ricreate
    old = {k: v for k, v in body.items() if k not in ("people", "person_projects")}
    old["absences"] = [{"id": 1, "person": "Anna - trasferta", "start_date": "2026-12-01", "end_date": "2026-12-02",
                        "color": None, "context": "work"}]
    assert client.post("/api/restore/json", json=old).status_code == 200
    team = client.get("/api/team?ctx=work").json()
    assert [p["name"] for p in team["people"]] == ["Anna"] and team["people"][0]["all_projects"] is True
    assert team["people"][0]["absences"][0]["description"] == "trasferta"


# ── Collegamento con task, Oggi e pagina Clienti ───────────────────────────────

def _absent_mario(client):
    mario = _person(client, "Mario")
    _absence(client, mario["id"], _d(3), _d(5), "ferie")
    return mario


def test_quick_add_completes_team_names_and_warns_about_absences(client):
    _person(client, "Mario")
    _person(client, "Marta Rossi")
    mario = next(p for p in client.get("/api/team?ctx=work").json()["people"] if p["name"] == "Mario")
    _absence(client, mario["id"], _d(3), _d(5), "ferie")
    def parse(text):
        return client.post("/api/quick-parse?ctx=work", json={"text": text}).json()
    assert parse("sentire cliente @mario")["assignee"] == "mario"
    assert parse("sentire cliente @MARI")["assignee"] == "mario"                       # prefisso unico → nome del Team
    assert parse("sentire cliente @mar")["assignee"] == "mar"                          # ambiguo (Mario/Marta): resta com'è
    assert parse("sentire cliente @luigi")["assignee"] == "luigi"                      # non nel Team: invariato (come prima)
    r = parse(f"preparare slide @mario entro il {(TODAY + timedelta(days=4)).strftime('%d/%m')}")
    assert r["warnings"] == [f"Mario è assente dal {(TODAY + timedelta(days=3)).strftime('%d/%m')} al {(TODAY + timedelta(days=5)).strftime('%d/%m')} (ferie)"]
    assert parse(f"preparare slide @mario entro il {(TODAY + timedelta(days=9)).strftime('%d/%m')}")["warnings"] == []
    assert parse("preparare slide @mario")["warnings"] == []                           # senza date nessun conflitto


def test_creating_or_editing_a_task_returns_absence_warnings(client):
    _absent_mario(client)
    res = client.post("/api/notes?ctx=work", json={"content": "report", "status": "todo", "assignee": "mario", "due_date": _d(4)})
    assert res.status_code == 201 and len(res.json()["warnings"]) == 1 and "Mario è assente" in res.json()["warnings"][0]
    ok = client.post("/api/notes?ctx=work", json={"content": "report 2", "status": "todo", "assignee": "mario", "due_date": _d(10)}).json()
    assert "warnings" not in ok
    # spostare la scadenza dentro l'assenza avvisa; cambiare altro no
    assert "warnings" in client.patch(f"/api/notes/{ok['id']}?ctx=work", json={"due_date": _d(4)}).json()
    assert "warnings" not in client.patch(f"/api/notes/{ok['id']}?ctx=work", json={"priority": "high"}).json()
    # riassegnare a chi è assente avvisa; un task completato no
    other = client.post("/api/notes?ctx=work", json={"content": "x", "status": "todo", "due_date": _d(4)}).json()
    assert "warnings" in client.patch(f"/api/notes/{other['id']}?ctx=work", json={"assignee": "mario"}).json()
    assert "warnings" not in client.patch(f"/api/notes/{other['id']}?ctx=work", json={"status": "done", "assignee": "mario"}).json()


def test_today_overview_lists_who_is_absent(client):
    mario, luca = _absent_mario(client), _person(client, "Luca")
    _absence(client, luca["id"], _d(-1), _d(1), "trasferta")
    absent = client.get("/api/overview?ctx=work").json()["absent"]
    assert [(a["person"], a["now"], a["description"]) for a in absent] == [("Luca", True, "trasferta"), ("Mario", False, "ferie")]
    assert client.get("/api/overview?ctx=home").json()["absent"] == []


def test_project_page_shows_absences_of_the_people_working_there(client):
    evogar, finops = _project(client, "EVOGAR", "CREDEM"), _project(client, "FINOPS", "BETA")
    mario, luca = _person(client, "Mario"), _person(client, "Luca")
    client.put(f"/api/team/people/{mario['id']}/projects?ctx=work", json={"project_ids": [evogar["id"]]})
    client.put(f"/api/team/people/{luca['id']}/projects?ctx=work", json={"project_ids": [finops["id"]]})
    _absence(client, mario["id"], _d(2), _d(3), "ferie")
    _absence(client, luca["id"], _d(2), _d(3), "trasferta")
    d = client.get("/api/hub/detail?ctx=work&cliente=CREDEM&project=EVOGAR").json()
    assert [a["person"] for a in d["absences"]] == ["Mario"]
    assert [a["person"] for a in client.get("/api/hub/detail?ctx=work&cliente=BETA").json()["absences"]] == ["Luca"]
