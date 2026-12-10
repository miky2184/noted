"""Report di avanzamento per cliente/progetto, costruito direttamente dai task (nessun modello AI).

Il testo è Markdown semplice (titoli, elenchi, grassetto/corsivo): è ciò che l'export DOCX/PDF
di noted gestisce meglio. Niente emoji nei titoli, pensato per essere mandato a un cliente
dopo averlo riletto e ritoccato.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from sqlmodel import Session, select

from db import crud
from db.models import Note

SECTIONS = ("done", "wip", "waiting", "overdue", "upcoming", "decisions", "notes")
_UPCOMING_DAYS = 14


def _fmt(d: Optional[date]) -> str:
    return d.strftime("%d/%m") if d else ""


def _one_line(text: str, limit: int = 140) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo else dt


def build_report(session: Session, ctx: str, cliente: Optional[str], project: Optional[str],
                 no_cliente: bool = False, no_project: bool = False, days: int = 7,
                 sections: tuple[str, ...] = SECTIONS, today: Optional[date] = None,
                 include_updates: bool = True) -> dict:
    today = today or date.today()
    start = datetime.combine(today - timedelta(days=days - 1), datetime.min.time())
    notes = session.exec(crud._scope(
        crud._exclude_milestone_tag(select(Note).where(Note.context == ctx)),
        cliente, project, no_cliente, no_project)).all()
    show_project = not project and not no_project      # report di cliente: indica il progetto su ogni voce

    def line(n: Note, meta: list[str]) -> str:
        prefix = f"**{n.project}** — " if show_project and n.project else ""
        extra = [m for m in meta if m]
        if n.assignee:
            extra.append("referente: " + ", ".join(a.strip() for a in n.assignee.split(",") if a.strip()))
        text = f"- {prefix}{_one_line(n.content)}" + (f" *({'; '.join(extra)})*" if extra else "")
        if include_updates and n.last_update and n.status != "done":
            when = _fmt(_naive(n.last_update_at).date()) if n.last_update_at else ""
            text += f" — aggiornamento{f' del {when}' if when else ''}: {_one_line(n.last_update, 160)}"
        return text

    open_ = [n for n in notes if n.status in crud._OPEN_STATUSES]
    by_due = lambda n: (n.due_date or date.max, n.priority != "high")
    done = sorted((n for n in notes if n.status == "done"
                   and _naive(n.completed_at or n.updated_at or n.created_at) >= start),
                  key=lambda n: _naive(n.completed_at or n.updated_at or n.created_at))
    wip = sorted((n for n in open_ if n.status == "wip"), key=by_due)
    waiting = sorted((n for n in open_ if n.status in ("waiting", "blocked")), key=by_due)
    overdue = sorted((n for n in open_ if n.due_date and n.due_date < today), key=by_due)
    horizon = today + timedelta(days=_UPCOMING_DAYS)
    upcoming = sorted((n for n in open_ if n.due_date and today <= n.due_date <= horizon), key=by_due)
    plain = sorted((n for n in notes if n.status is None and _naive(n.created_at) >= start),
                   key=lambda n: _naive(n.created_at))
    next_due = min((n.due_date for n in open_ if n.due_date and n.due_date >= today), default=None)

    scope = " › ".join(x for x in (
        cliente if cliente else ("Senza cliente" if no_cliente else ""),
        project if project else ("Senza progetto" if no_project else "")) if x) or "Tutti i progetti"
    out = [f"# Stato avanzamento — {scope}",
           f"*Periodo: {_fmt(today - timedelta(days=days - 1))}/{(today - timedelta(days=days - 1)).year}"
           f" – {today.strftime('%d/%m/%Y')} · aggiornato al {today.strftime('%d/%m/%Y')}*", ""]

    out += ["## Sintesi",
            f"- Completate nel periodo: {len(done)}",
            f"- Attività aperte: {len(open_)}" + (f" (di cui {len(overdue)} in ritardo)" if overdue else ""),
            f"- In attesa o bloccate: {len(waiting)}"]
    if next_due:
        out.append(f"- Prossima scadenza: {next_due.strftime('%d/%m/%Y')}")
    out.append("")

    def section(key: str, title: str, items: list[Note], meta) -> None:
        if key in sections and items:
            out.extend([f"## {title}", *(line(n, meta(n)) for n in items), ""])

    section("done", "Completato", done,
            lambda n: [f"completata il {_fmt(_naive(n.completed_at or n.updated_at).date())}"])
    section("wip", "In corso", wip, lambda n: [f"scadenza {_fmt(n.due_date)}" if n.due_date else ""])
    section("waiting", "In attesa / bloccate", waiting,
            lambda n: ["bloccata" if n.status == "blocked" else "in attesa",
                       f"scadenza {_fmt(n.due_date)}" if n.due_date else ""])
    section("overdue", "In ritardo", overdue,
            lambda n: [f"scaduta il {n.due_date.strftime('%d/%m/%Y')}"])
    section("upcoming", f"Prossime scadenze ({_UPCOMING_DAYS} giorni)",
            [n for n in upcoming if n not in overdue],
            lambda n: [f"scadenza {n.due_date.strftime('%d/%m/%Y')}", "priorità alta" if n.priority == "high" else ""])
    if "decisions" in sections:
        decisions = crud.get_decisions(session, ctx, cliente, project, no_cliente, no_project, since=start, limit=30)
        if decisions:
            out.append("## Decisioni prese")
            for d in sorted(decisions, key=lambda x: x["date"]):
                pref = f"**{d['project']}** — " if show_project and d["project"] else ""
                out.append(f"- {pref}{_one_line(d['text'])} *({date.fromisoformat(d['date']).strftime('%d/%m')}, {_one_line(d['meeting'], 60)})*")
            out.append("")
    # i verbali dei meeting hanno già le loro decisioni sopra: gli appunti "semplici" restano qui
    section("notes", "Appunti del periodo",
            [n for n in plain if "meeting" not in n.tags_list()],
            lambda n: [_fmt(_naive(n.created_at).date())])

    if len(out) <= 9 and not (done or open_ or plain):
        out.append("Nessuna attività registrata.")
    return {"markdown": "\n".join(out).rstrip() + "\n", "scope": scope}
