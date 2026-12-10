"""Fatti per il Recap: cosa è successo davvero in un periodo, ricavato dai dati (nessun modello AI).

Il vecchio recap guardava solo le note CREATE nel giorno: non vedeva un task chiuso oggi che esisteva
da una settimana, né gli aggiornamenti scritti, né meeting e solleciti. Qui si raccolgono i fatti veri;
l'AI locale li riscrive in forma leggibile (v. ai/recap.py), ma può usare solo questi.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from sqlmodel import Session, select

from db import crud
from db.models import Note, NoteUpdate
from web.services.meeting import parse_meeting

MAX_ITEMS = 25            # per sezione: il resto diventa "…e altri N"
UPCOMING_DAYS = 7


@dataclass
class RecapFacts:
    kind: str                      # "daily" | "weekly"
    start: date
    end: date
    completed: list[Note] = field(default_factory=list)
    updates: list[tuple[Note, NoteUpdate]] = field(default_factory=list)
    created: list[Note] = field(default_factory=list)          # nuove attività ancora aperte
    notes: list[Note] = field(default_factory=list)            # appunti senza stato
    meetings: list[tuple[Note, dict]] = field(default_factory=list)
    followups: list[Note] = field(default_factory=list)        # solleciti scaduti o di oggi
    overdue: list[Note] = field(default_factory=list)
    blocked: list[Note] = field(default_factory=list)          # in attesa / bloccati
    upcoming: list[Note] = field(default_factory=list)         # scadenze nei prossimi 7 giorni

    def is_empty(self) -> bool:
        """Nessuna attività REGISTRATA nel periodo (le cose "da seguire" da sole non fanno un recap)."""
        return not (self.completed or self.updates or self.created or self.notes or self.meetings)

    def count(self) -> int:
        return len(self.completed) + len(self.updates) + len(self.created) + len(self.notes) + len(self.meetings)


def _naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo else dt


def build_facts(session: Session, ctx: str, kind: str = "daily", day: Optional[date] = None,
                today: Optional[date] = None) -> RecapFacts:
    today = today or date.today()
    end = day or today
    start = end if kind == "daily" else end - timedelta(days=6)
    lo = datetime.combine(start, datetime.min.time())
    hi = datetime.combine(end, datetime.max.time())
    facts = RecapFacts(kind=kind, start=start, end=end)

    notes = session.exec(crud._exclude_milestone_tag(select(Note).where(Note.context == ctx))).all()
    for n in notes:
        is_meeting = "meeting" in n.tags_list()
        created = _naive(n.created_at)
        if is_meeting:
            if lo <= created <= hi:
                facts.meetings.append((n, parse_meeting(n.content)))
            continue
        if n.status == "done":
            done_at = _naive(n.completed_at or n.updated_at or n.created_at)
            if lo <= done_at <= hi:
                facts.completed.append(n)
        elif n.status in crud._OPEN_STATUSES and lo <= created <= hi:
            facts.created.append(n)
        elif n.status is None and lo <= created <= hi:
            facts.notes.append(n)

    ups = session.exec(
        select(Note, NoteUpdate).join(NoteUpdate, NoteUpdate.note_id == Note.id)
        .where(Note.context == ctx).order_by(NoteUpdate.created_at)).all()
    facts.updates = [(n, u) for n, u in ups if lo <= _naive(u.created_at) <= hi and "meeting" not in n.tags_list()]

    # da seguire: stato ATTUALE dei task aperti, ciascuno in una sola categoria (sollecito > ritardo > attesa > scadenza)
    open_ = [n for n in notes if n.status in crud._OPEN_STATUSES and "meeting" not in n.tags_list()]
    facts.followups = sorted((n for n in open_ if n.followup_date and n.followup_date <= today), key=lambda n: n.followup_date)
    seen = {n.id for n in facts.followups}
    facts.overdue = sorted((n for n in open_ if n.id not in seen and n.due_date and n.due_date < today), key=lambda n: n.due_date)
    seen |= {n.id for n in facts.overdue}
    facts.blocked = [n for n in open_ if n.id not in seen and n.status in ("waiting", "blocked")]
    seen |= {n.id for n in facts.blocked}
    horizon = today + timedelta(days=UPCOMING_DAYS)
    facts.upcoming = sorted((n for n in open_ if n.id not in seen and n.due_date and today <= n.due_date <= horizon),
                            key=lambda n: n.due_date)
    facts.completed.sort(key=lambda n: _naive(n.completed_at or n.updated_at))
    facts.created.sort(key=lambda n: n.created_at.replace(tzinfo=None))
    facts.notes.sort(key=lambda n: n.created_at.replace(tzinfo=None))
    return facts


# ── Testo dei fatti (per il prompt, e come recap senza AI) ─────────────────────

def _short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _where(n: Note) -> str:
    place = " › ".join(x for x in (n.cliente, n.project) if x)
    return f"**{place}** — " if place else ""


def _section(title: str, lines: list[str]) -> list[str]:
    if not lines:
        return []
    shown = lines[:MAX_ITEMS]
    if len(lines) > MAX_ITEMS:
        shown.append(f"- …e altri {len(lines) - MAX_ITEMS}")
    return [f"## {title}", *shown, ""]


def facts_markdown(f: RecapFacts) -> str:
    weekly = f.kind == "weekly"
    ref = lambda n: f"[N{n.id}]"
    out: list[str] = []
    out += _section("✅ Completato" + (" questa settimana" if weekly else ""),
                    [f"- {_where(n)}{_short(n.content)} {ref(n)}" for n in f.completed])
    out += _section("🔄 Novità e aggiornamenti",
                    [f"- {_where(n)}{_short(n.content, 90)} {ref(n)} — {_naive(u.created_at).strftime('%d/%m %H:%M') if weekly else _naive(u.created_at).strftime('%H:%M')}: {_short(u.content)}"
                     for n, u in f.updates]
                    + [f"- Nuova attività: {_where(n)}{_short(n.content)} {ref(n)}" for n in f.created]
                    + [f"- Appunto: {_where(n)}{_short(n.content)} {ref(n)}" for n in f.notes])
    meeting_lines = []
    for n, m in f.meetings:
        line = f"- {_where(n)}**{m['title']}** {ref(n)}"
        if m["decisions"]:
            line += " — decisioni: " + "; ".join(_short(d, 100) for d in m["decisions"])
        if m["actions"]:
            line += " — azioni: " + "; ".join(_short(a, 100) for a in m["actions"])
        meeting_lines.append(line)
    out += _section("📌 Meeting e decisioni", meeting_lines)
    follow = ([f"- 🔔 Da sollecitare: {_where(n)}{_short(n.content)} {ref(n)} (dal {n.followup_date.strftime('%d/%m')})" for n in f.followups]
              + [f"- In ritardo: {_where(n)}{_short(n.content)} {ref(n)} (scaduto il {n.due_date.strftime('%d/%m')})" for n in f.overdue]
              + [f"- {'Bloccato' if n.status == 'blocked' else 'In attesa'}: {_where(n)}{_short(n.content)} {ref(n)}"
                 + (f" — {_short(n.last_update, 80)}" if n.last_update else "") for n in f.blocked])
    out += _section("⚠️ Da seguire", follow)
    out += _section("🗓 Scadenze nei prossimi 7 giorni",
                    [f"- {n.due_date.strftime('%d/%m')} — {_where(n)}{_short(n.content)} {ref(n)}" for n in f.upcoming])
    return "\n".join(out).strip() + "\n"


def period_label(f: RecapFacts) -> str:
    if f.kind == "daily":
        return f.end.strftime("%d/%m/%Y")
    return f"{f.start.strftime('%d/%m')} – {f.end.strftime('%d/%m/%Y')}"
