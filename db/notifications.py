"""Riepilogo mattutino per le notifiche (menu bar): solleciti, scadenze di oggi, task scaduti.

Qui c'è solo la logica (cosa notificare e quando), senza dipendenze da macOS: l'invio vero lo fa
il tray (cli/tray.py). Una sola notifica riassuntiva — non una per task — e nessuna se non c'è
nulla da segnalare.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from sqlmodel import Session, select

from db import crud
from db.models import Note

_MAX_LINES = 3
_LINE_CHARS = 70
CATCH_UP_HOURS = 9          # se il Mac era in stop all'orario, la notifica parte al risveglio entro 9 ore


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _LINE_CHARS else text[:_LINE_CHARS - 1] + "…"


def build_digest(session: Session, today: Optional[date] = None) -> Optional[dict]:
    """None se non c'è nulla da segnalare. Un task compare in una sola categoria, nell'ordine
    sollecito → scaduto → scade oggi. Considera tutti i contesti; i meeting non sono task."""
    today = today or date.today()
    stmt = crud._exclude_meetings(crud._exclude_milestone_tag(
        select(Note).where(Note.status.in_(crud._OPEN_STATUSES))))
    notes = session.exec(stmt).all()

    followups = sorted((n for n in notes if n.followup_date and n.followup_date <= today),
                       key=lambda n: n.followup_date)
    seen = {n.id for n in followups}
    overdue = sorted((n for n in notes if n.id not in seen and n.due_date and n.due_date < today),
                     key=lambda n: n.due_date)
    seen |= {n.id for n in overdue}
    due_today = [n for n in notes if n.id not in seen and n.due_date == today]
    if not (followups or overdue or due_today):
        return None

    parts = []
    if followups:
        parts.append(f"{len(followups)} {'sollecito' if len(followups) == 1 else 'solleciti'}")
    if overdue:
        parts.append(f"{len(overdue)} {'scaduta' if len(overdue) == 1 else 'scadute'}")
    if due_today:
        parts.append(f"{len(due_today)} in scadenza oggi")

    items = ([("🔔", n) for n in followups] + [("⚠️", n) for n in overdue] + [("📅", n) for n in due_today])
    lines = [f"{icon} {_short(n.content)}" for icon, n in items[:_MAX_LINES]]
    if len(items) > _MAX_LINES:
        lines.append(f"…e altri {len(items) - _MAX_LINES}")
    return {
        "title": "noted — da fare oggi",
        "subtitle": " · ".join(parts),
        "message": "\n".join(lines),
        "counts": {"followups": len(followups), "overdue": len(overdue), "due_today": len(due_today)},
    }


def should_notify(now: datetime, cfg: dict, last_sent: Optional[str]) -> bool:
    """Vero se è il momento di mandare il riepilogo di oggi: attivo, giorno lavorativo scelto,
    orario raggiunto (ma non da più di CATCH_UP_HOURS) e non già mandato oggi."""
    if not cfg.get("enabled"):
        return False
    if now.weekday() not in cfg.get("days", []):
        return False
    hour, minute = (int(x) for x in cfg["time"].split(":"))
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < start or now >= start + timedelta(hours=CATCH_UP_HOURS):
        return False
    return last_sent != now.date().isoformat()
