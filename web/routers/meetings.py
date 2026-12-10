"""Note di meeting: creazione/modifica con contenuto strutturato (v. web/services/meeting.py)."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from db import crud
from db.engine import get_session
from web.deps import get_ctx, note_dict
from web.services import meeting
from web.routers.notes import _sync_links

router = APIRouter()


class MeetingBody(BaseModel):
    title: str = ""
    participants: str = ""
    notes: str = ""
    decisions: str = ""        # una per riga
    actions: str = ""          # una per riga
    cliente: Optional[str] = None
    project: Optional[str] = None
    created_on: Optional[str] = None


def _content(b: MeetingBody) -> str:
    return meeting.build_content(b.title, b.participants, b.notes, b.decisions, b.actions)


@router.post("/api/meeting", status_code=201)
async def api_create_meeting(request: Request, body: MeetingBody):
    ctx = get_ctx(request)
    if not any([body.title.strip(), body.notes.strip(), body.decisions.strip(), body.actions.strip()]):
        raise HTTPException(status_code=400, detail="Meeting vuoto")
    with get_session() as session:
        note = crud.add_note(
            session, content=_content(body), tags=meeting.MEETING_TAG,
            cliente=(body.cliente or "").strip().upper() or None,
            project=(body.project or "").strip().upper() or None,
            ctx=ctx, created_on=date.fromisoformat(body.created_on) if body.created_on else None)
        _sync_links(session, note)                         # i link incollati negli appunti finiscono nei Link
        return note_dict(note)


@router.get("/api/meeting/{note_id}")
async def api_get_meeting(note_id: int, request: Request):
    ctx = get_ctx(request)
    with get_session() as session:
        note = crud.get_note_for_ctx(session, note_id, ctx=ctx)
        if not note or not meeting.is_meeting(note.tags_list()):
            raise HTTPException(status_code=404, detail="Meeting non trovato")
        return {"note": note_dict(note), "meeting": meeting.parse_meeting(note.content)}


@router.put("/api/meeting/{note_id}")
async def api_update_meeting(note_id: int, request: Request, body: MeetingBody):
    ctx = get_ctx(request)
    with get_session() as session:
        note = crud.get_note_for_ctx(session, note_id, ctx=ctx)
        if not note or not meeting.is_meeting(note.tags_list()):
            raise HTTPException(status_code=404, detail="Meeting non trovato")
        cliente = (body.cliente or "").strip().upper()
        project = (body.project or "").strip().upper()
        note = crud.edit_note(session, note_id, content=_content(body),
                              cliente=cliente or None, clear_cliente=not cliente,
                              project=project, ctx=ctx)
        _sync_links(session, note)
        return note_dict(note)
