"""Anteprima dell'inserimento rapido: interpreta una riga di testo (v. web/services/quick_add.py)."""
from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlmodel import select

from db import crud, team
from db.engine import get_session
from db.models import Client, GanttProject, Note
from web.deps import get_ctx
from db.recurrence import label
from web.services.quick_add import parse_quick

router = APIRouter()


class QuickParse(BaseModel):
    text: str


def known_names(session, ctx: str) -> tuple[list[str], list[tuple[str, str | None]]]:
    clients = {c.name for c in session.exec(select(Client).where(Client.context == ctx)).all()}
    pairs: dict[str, dict[str, int]] = {}
    for proj, cli in session.exec(
        select(Note.project, Note.cliente).where(Note.context == ctx, Note.project.isnot(None))
    ).all():
        pairs.setdefault(proj, {})
        if cli:
            pairs[proj][cli] = pairs[proj].get(cli, 0) + 1
            clients.add(cli)
    for p in session.exec(select(GanttProject).where(GanttProject.context == ctx, GanttProject.is_background == False)).all():  # noqa: E712
        pairs.setdefault(p.name, {})
    projects = [(p, max(c, key=c.get) if c else None) for p, c in pairs.items()]
    return sorted(clients), projects


@router.post("/api/quick-parse")
async def api_quick_parse(request: Request, body: QuickParse):
    ctx = get_ctx(request)
    with get_session() as session:
        clients, projects = known_names(session, ctx)
        people = [p.name for p in team.get_people(session, ctx)]
        result = parse_quick(body.text, date.today(), clients, projects, people)
        # un assegnatario del Team assente nel giorno di scadenza/inizio: avviso già nell'anteprima
        days = [date.fromisoformat(result[k]) for k in ("due_date", "start_date") if result.get(k)]
        names = result["assignee"].split(",") if result.get("assignee") else []
        result["warnings"] = team.absence_warnings(session, ctx, names, days)
    result["recurrence_label"] = label(result["recurrence"])
    return result
