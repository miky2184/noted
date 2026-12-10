"""Ricerca globale: un campo che cerca in TUTTE le note (di qualunque giorno e stato), nei loro
aggiornamenti e nei verbali dei meeting.

Il confronto avviene in Python, non in SQL, perché deve ignorare maiuscole e accenti ("perche" trova
"perché", "è"/"E"): il LIKE di SQLite sa farlo solo per l'ASCII. Per un archivio personale (migliaia di
note al più) è più che abbastanza veloce; tutte le parole devono comparire (AND), in qualunque ordine,
anche in campi diversi (es. cliente + testo).
"""
import re
import unicodedata
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from db import crud
from db.models import Note, NoteUpdate

MIN_CHARS = 2
SNIPPET_RADIUS = 70


def normalize(text: Optional[str]) -> str:
    """Minuscolo e senza accenti, per confronti tolleranti."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def split_terms(query: str) -> list[str]:
    return [t for t in re.findall(r"\w+", normalize(query), flags=re.UNICODE) if t]


def _snippet(text: str, terms: list[str]) -> str:
    """Estratto di testo attorno alla prima parola trovata (i simboli markdown dei verbali sono tolti)."""
    clean = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    clean = " ".join(clean.split())
    low = normalize(clean)
    pos = min((low.find(t) for t in terms if low.find(t) >= 0), default=0)
    start = max(0, pos - SNIPPET_RADIUS // 2)
    end = min(len(clean), start + SNIPPET_RADIUS * 2)
    if end - start < SNIPPET_RADIUS * 2:
        start = max(0, end - SNIPPET_RADIUS * 2)
    out = clean[start:end].strip()
    return ("…" if start > 0 else "") + out + ("…" if end < len(clean) else "")


def search_everything(session: Session, query: str, ctx: str = "default", limit: int = 40) -> dict:
    terms = split_terms(query)
    if not terms or len(query.strip()) < MIN_CHARS:
        return {"query": query, "terms": terms, "total": 0, "results": []}

    notes = session.exec(crud._exclude_milestone_tag(select(Note).where(Note.context == ctx))).all()
    updates: dict[int, list[NoteUpdate]] = {}
    for u in session.exec(select(NoteUpdate).join(Note, Note.id == NoteUpdate.note_id)
                          .where(Note.context == ctx).order_by(NoteUpdate.created_at.desc())).all():
        updates.setdefault(u.note_id, []).append(u)

    phrase = " ".join(terms)
    hits = []
    for n in notes:
        fields = {
            "testo": normalize(n.content),
            "cliente": normalize(n.cliente),
            "progetto": normalize(n.project),
            "assegnatario": normalize(n.assignee),
            "tag": normalize(n.tags),
        }
        upd = [(u, normalize(u.content)) for u in updates.get(n.id, [])]
        haystack = " ".join(fields.values()) + " " + " ".join(t for _, t in upd)
        if not all(t in haystack for t in terms):
            continue
        matched = [name for name, val in fields.items() if any(t in val for t in terms)]
        matched_updates = [u for u, t in upd if any(term in t for term in terms)]
        if matched_updates:
            matched.append("aggiornamento")
        # punteggio: testo > progetto/cliente > aggiornamenti; la frase intera nel testo vale di più
        score = (3 * sum(t in fields["testo"] for t in terms) + (5 if phrase in fields["testo"] else 0)
                 + 2 * sum(t in fields["cliente"] or t in fields["progetto"] for t in terms)
                 + sum(t in fields["assegnatario"] or t in fields["tag"] for t in terms)
                 + (1 if matched_updates else 0))
        created = n.created_at.replace(tzinfo=None) if n.created_at.tzinfo else n.created_at
        hits.append((score, created, n, matched, matched_updates))

    hits.sort(key=lambda h: (-h[0], -h[1].timestamp()))
    results = []
    for score, created, n, matched, matched_updates in hits[:limit]:
        in_text = "testo" in matched
        results.append({
            "id": n.id,
            "kind": "meeting" if "meeting" in n.tags_list() else ("task" if n.status else "note"),
            "snippet": _snippet(n.content, terms) if in_text or not matched_updates else _snippet(n.content, [])[:140],
            "update_snippet": _snippet(matched_updates[0].content, terms) if matched_updates else None,
            "status": n.status, "cliente": n.cliente, "project": n.project, "assignee": n.assignee,
            "due_date": str(n.due_date) if n.due_date else None,
            "created_at": n.created_at.isoformat(),
            "matched": matched,
        })
    return {"query": query, "terms": terms, "total": len(hits), "results": results}
