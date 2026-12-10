"""Note di meeting: contenuto strutturato (partecipanti, appunti, decisioni, azioni).

Una nota di meeting è una normale nota con tag `meeting`: nessuna tabella nuova, resta
ricercabile e visibile a "Chiedi". Il contenuto ha un formato fisso e leggibile anche a occhio:

    # Titolo
    Partecipanti: Rossi, Bianchi

    ## Appunti
    testo libero…

    ## Decisioni
    - decisione uno

    ## Azioni
    - azione uno

`build_content` e `parse_meeting` sono l'uno l'inverso dell'altro, così decisioni e azioni
si possono estrarre come DATI (registro decisioni, creazione task) senza usare l'AI.
"""
import re
from typing import Optional

MEETING_TAG = "meeting"
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_SECTION = re.compile(r"^##\s+(.+?)\s*$")


def _clean_lines(text: str) -> list[str]:
    """Una voce per riga, senza puntini/numerazione e senza righe vuote."""
    out = []
    for line in (text or "").splitlines():
        line = _BULLET.sub("", line).strip()
        if line:
            out.append(line)
    return out


def build_content(title: str, participants: str = "", notes: str = "",
                  decisions: str = "", actions: str = "") -> str:
    parts = [f"# {title.strip() or 'Meeting'}"]
    people = ", ".join(p.strip() for p in re.split(r"[,;\n]", participants or "") if p.strip())
    if people:
        parts.append(f"Partecipanti: {people}")
    if (notes or "").strip():
        parts += ["", "## Appunti", notes.strip()]
    dec, act = _clean_lines(decisions), _clean_lines(actions)
    if dec:
        parts += ["", "## Decisioni", *[f"- {d}" for d in dec]]
    if act:
        parts += ["", "## Azioni", *[f"- {a}" for a in act]]
    return "\n".join(parts) + "\n"


def parse_meeting(content: str) -> dict:
    """Inverso di build_content. Tollerante: un contenuto modificato a mano senza sezioni
    finisce interamente negli appunti."""
    title, participants = "", []
    sections: dict[str, list[str]] = {"appunti": [], "decisioni": [], "azioni": []}
    current: Optional[str] = None
    loose: list[str] = []
    for line in (content or "").splitlines():
        if not title and line.startswith("# "):
            title = line[2:].strip()
            continue
        if current is None and line.lower().startswith("partecipanti:"):
            participants = [p.strip() for p in line.split(":", 1)[1].split(",") if p.strip()]
            continue
        m = _SECTION.match(line)
        if m:
            current = m.group(1).lower()
            sections.setdefault(current, [])
            continue
        (sections[current] if current is not None else loose).append(line)
    notes = "\n".join(sections["appunti"]).strip()
    if loose and any(l.strip() for l in loose) and not notes:
        notes = "\n".join(loose).strip()
    return {
        "title": title or "Meeting",
        "participants": participants,
        "notes": notes,
        "decisions": _clean_lines("\n".join(sections["decisioni"])),
        "actions": _clean_lines("\n".join(sections["azioni"])),
    }


def is_meeting(tags: list[str]) -> bool:
    return MEETING_TAG in tags


def summary(content: str) -> dict:
    """Riepilogo leggero per le liste di note (titolo, conteggi, prime decisioni)."""
    p = parse_meeting(content)
    return {"title": p["title"], "participants": p["participants"],
            "decisions": p["decisions"][:3], "decision_count": len(p["decisions"]),
            "action_count": len(p["actions"])}
