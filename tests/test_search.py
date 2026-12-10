from datetime import date, timedelta

from db.search import normalize, split_terms


def _mk(client, ctx="work", **kw):
    res = client.post(f"/api/notes?ctx={ctx}", json={"content": "x", **kw})
    assert res.status_code == 201, res.text
    return res.json()


def _search(client, q, ctx="work", **params):
    res = client.get("/api/search/all", params={"q": q, "ctx": ctx, **params})
    assert res.status_code == 200, res.text
    return res.json()


def test_normalize_ignores_case_and_accents():
    assert normalize("Perché È già così") == "perche e gia cosi"
    assert normalize(None) == "" and split_terms("  Gestione  ISSUE_GIFT-CARD ") == ["gestione", "issue_gift", "card"]


def test_finds_notes_of_any_day_and_status_including_done(client):
    old = _mk(client, content="Ripristino gestione ISSUE_GIFT_CARD", status="done", cliente="DB", project="MONITORING TOOL")
    _mk(client, content="chiamare Rossi", status="todo")
    note = _mk(client, content="appunto libero sulla gift card")
    r = _search(client, "gift card")
    assert r["total"] == 2 and {x["id"] for x in r["results"]} == {old["id"], note["id"]}
    assert {x["kind"] for x in r["results"]} == {"task", "note"}
    assert _search(client, "inesistente")["results"] == []


def test_case_and_accent_insensitive_and_all_words_required(client):
    _mk(client, content="Verificare perché il consumer è fermo", status="todo")
    _mk(client, content="il consumer funziona", status="todo")
    assert _search(client, "PERCHE consumer")["total"] == 1                    # accenti e maiuscole ignorati
    assert _search(client, "perche e fermo")["total"] == 1
    assert _search(client, "consumer")["total"] == 2
    assert _search(client, "consumer fermo")["total"] == 1                     # tutte le parole (AND)
    assert _search(client, "fermo consumer")["total"] == 1                     # in qualunque ordine


def test_words_may_come_from_different_fields(client):
    n = _mk(client, content="verificare utenze", status="todo", cliente="CREDEM", project="EVOGAR", assignee="mario")
    assert [x["id"] for x in _search(client, "credem utenze")["results"]] == [n["id"]]       # cliente + testo
    assert [x["id"] for x in _search(client, "evogar mario")["results"]] == [n["id"]]        # progetto + assegnatario
    r = _search(client, "credem")["results"][0]
    assert "cliente" in r["matched"] and r["cliente"] == "CREDEM"


def test_finds_text_that_only_lives_in_updates(client):
    n = _mk(client, content="fatturazione personale", status="wip")
    client.post(f"/api/notes/{n['id']}/updates?ctx=work", json={"content": "in attesa esecuzione AMS"})
    r = _search(client, "esecuzione ams")["results"]
    assert [x["id"] for x in r] == [n["id"]] and "aggiornamento" in r[0]["matched"]
    assert "AMS" in r[0]["update_snippet"]


def test_meetings_are_searchable_and_marked(client):
    m = client.post("/api/meeting?ctx=work", json={"title": "SAL Evogar", "decisions": "Partire dal modulo utenze",
                                                    "cliente": "CREDEM", "project": "EVOGAR"}).json()
    r = _search(client, "modulo utenze")["results"]
    assert [(x["id"], x["kind"]) for x in r] == [(m["id"], "meeting")]
    assert "##" not in r[0]["snippet"] and "Partire dal modulo utenze" in r[0]["snippet"]


def test_ranking_prefers_text_matches_over_incidental_ones(client):
    incidental = _mk(client, content="altro", status="todo", project="BONIFICI")
    exact = _mk(client, content="sistemare i bonifici istantanei", status="todo")
    r = _search(client, "bonifici")["results"]
    assert [x["id"] for x in r] == [exact["id"], incidental["id"]]               # il testo conta più del solo progetto


def test_snippet_is_centered_on_the_match_and_trimmed(client):
    _mk(client, content=("lorem ipsum " * 30) + "PAROLA_CHIAVE importante " + ("dolor sit " * 30), status="todo")
    s = _search(client, "parola_chiave")["results"][0]["snippet"]
    assert "PAROLA_CHIAVE" in s and s.startswith("…") and s.endswith("…") and len(s) < 200


def test_scope_limits_and_short_queries(client):
    for i in range(7):
        _mk(client, content=f"voce numero {i} sul progetto alfa", status="todo")
    _mk(client, ctx="home", content="voce alfa di casa", status="todo")
    r = _search(client, "alfa", limit=5)
    assert r["total"] == 7 and len(r["results"]) == 5                           # total = tutte le corrispondenze, results = prime 5
    assert all("casa" not in x["snippet"] for x in _search(client, "alfa")["results"])      # altri contesti esclusi
    assert _search(client, "a")["results"] == [] and _search(client, "")["results"] == [] and _search(client, "   ")["results"] == []
    assert client.get("/api/search/all", params={"q": "alfa", "limit": 0}).status_code == 422


def test_milestone_tracking_notes_are_not_searchable(client):
    _mk(client, content="Release", tags="milestone", due_date=(date.today() + timedelta(days=3)).isoformat())
    assert _search(client, "release")["results"] == []
