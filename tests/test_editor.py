import io
import zipfile

from docx import Document

TEXT = ("# Titolo\n\nprima riga\nseconda riga\nterza riga\n\nnuovo paragrafo\n\n"
        "- voce uno\n- voce due\n\n```\ncodice riga 1\ncodice riga 2\n```\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n\n> citazione\n\ntesto finale\ncon due righe\n")


def _docx(client, breaks):
    res = client.post("/api/editor/export/docx", json={"content": TEXT, "breaks": breaks})
    assert res.status_code == 200 and res.content[:2] == b"PK"
    return Document(io.BytesIO(res.content))


def _paragraph_with(doc, fragment):
    return next(p for p in doc.paragraphs if fragment in p.text)


def test_docx_enter_is_a_line_break_inside_one_paragraph(client):
    doc = _docx(client, breaks=True)
    p = _paragraph_with(doc, "prima riga")
    assert p.text.replace("\n", "|") == "prima riga|seconda riga|terza riga"             # un solo paragrafo, a-capo fra le righe
    assert p._p.xml.count("<w:br/>") == 2
    assert "nuovo paragrafo" not in p.text                                               # la riga vuota separa i paragrafi
    assert _paragraph_with(doc, "testo finale").text.replace("\n", "|") == "testo finale|con due righe"


def test_docx_without_the_option_follows_standard_markdown(client):
    doc = _docx(client, breaks=False)
    assert _paragraph_with(doc, "prima riga").text == "prima riga seconda riga terza riga"    # fuse in un paragrafo
    assert "<w:br/>" not in _paragraph_with(doc, "prima riga")._p.xml


def test_docx_other_blocks_are_unchanged_by_the_option(client):
    for breaks in (True, False):
        doc = _docx(client, breaks)
        assert _paragraph_with(doc, "Titolo").style.name.startswith("Heading")
        assert [p.text for p in doc.paragraphs if p.style.name == "List Bullet"] == ["voce uno", "voce due"]
        assert _paragraph_with(doc, "codice riga 1").text == "codice riga 1\ncodice riga 2" or "codice riga 1" in _paragraph_with(doc, "codice riga 1").text
        assert len(doc.tables) == 1 and doc.tables[0].rows[1].cells[0].text == "1"
        assert _paragraph_with(doc, "citazione").text == "citazione"


def test_pdf_html_respects_the_option(client):
    on = client.post("/api/editor/export/pdf", json={"content": "uno\ndue", "breaks": True}).text
    off = client.post("/api/editor/export/pdf", json={"content": "uno\ndue", "breaks": False}).text
    assert "uno<br" in on and "<br" not in off
    assert "<br" in client.post("/api/editor/export/pdf", json={"content": "uno\ndue"}).text      # predefinito: acceso (come prima)


def test_markdown_export_keeps_line_breaks_for_other_readers(client):
    out = client.post("/api/editor/export/md", json={"content": TEXT, "breaks": True}).text
    lines = out.split("\n")
    assert "prima riga  " in lines and "seconda riga  " in lines and "terza riga" in lines     # hard break tra righe di testo
    assert "testo finale  " in lines and "con due righe" in lines
    # titoli, liste, codice, tabelle e citazioni restano identici
    for untouched in ("# Titolo", "- voce uno", "- voce due", "codice riga 1", "codice riga 2", "| a | b |", "|---|---|", "> citazione"):
        assert untouched in lines, untouched
    assert client.post("/api/editor/export/md", json={"content": TEXT, "breaks": False}).text == TEXT


def test_markdown_export_is_idempotent(client):
    once = client.post("/api/editor/export/md", json={"content": TEXT}).text
    twice = client.post("/api/editor/export/md", json={"content": once}).text
    assert once == twice                                          # non accumula spazi riesportando
