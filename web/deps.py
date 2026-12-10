from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from db import recurrence
from web.services import meeting


templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def note_dict(n):
    return {
        "id": n.id,
        "content": n.content,
        "tags": n.tags_list(),
        "cliente": n.cliente,
        "project": n.project,
        "priority": n.priority,
        "start_date": str(n.start_date) if n.start_date else None,
        "due_date": str(n.due_date) if n.due_date else None,
        "followup_date": str(n.followup_date) if n.followup_date else None,
        # riepilogo del meeting (titolo, conteggi, prime decisioni) solo per le note con tag "meeting"
        "meeting": meeting.summary(n.content) if meeting.is_meeting(n.tags_list()) else None,
        "update_count": n.update_count or 0,
        "last_update": n.last_update,
        "last_update_at": n.last_update_at.isoformat() if n.last_update_at else None,
        "recurrence": n.recurrence,
        "recurrence_label": recurrence.label(n.recurrence),
        "status": n.status,
        "assignee": n.assignee,
        "milestone_id": n.milestone_id,
        "stream_id": n.stream_id,
        "email_subject": n.email_subject,
        "email_body": n.email_body,
        "created_at": n.created_at.isoformat(),
    }


def link_chip(l) -> dict:
    """Link collegato a una nota, in forma compatta per le schede."""
    return {"id": l.id, "title": l.title, "url": l.url}


def doc_dict(d):
    return {
        "id": d.id,
        "note_id": d.note_id,
        "rel_path": d.rel_path,
        "orig_name": d.orig_name,
        "mime_type": d.mime_type,
        "size_bytes": d.size_bytes,
        "analysis": d.analysis,
        "created_at": d.created_at.isoformat(),
    }


def get_ctx(request: Request) -> str:
    return request.query_params.get("ctx", "default").lower().strip()
