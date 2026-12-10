"""Pagina cliente/progetto: tutto ciò che riguarda un cliente o un progetto in un posto solo."""
import re
from datetime import date
from typing import Optional

from fastapi import APIRouter, Query, Request

from db import crud, team
from db.engine import get_session
from web.deps import doc_dict, get_ctx, note_dict
from web.routers.links import link_dict
from web.services import meeting as meeting_svc
from web.services.report import SECTIONS, build_report

router = APIRouter()


@router.get("/api/hub")
async def api_hub_index(request: Request):
    ctx = get_ctx(request)
    with get_session() as session:
        return crud.get_hub_index(session, ctx=ctx)


@router.get("/api/hub/detail")
async def api_hub_detail(request: Request, cliente: Optional[str] = Query(None),
                         project: Optional[str] = Query(None),
                         no_cliente: bool = Query(False), no_project: bool = Query(False)):
    ctx = get_ctx(request)
    with get_session() as session:
        d = crud.get_hub_detail(session, ctx=ctx, cliente=cliente or None, project=project or None,
                                no_cliente=no_cliente, no_project=no_project)
        deps = crud.get_deps_bulk(session, [n.id for n in d["open"]], ctx=ctx)

        def enrich(n):
            x = note_dict(n)
            nd = deps.get(n.id, {})
            x["blockers"] = nd.get("blocker_notes", [])
            x["blocking"] = nd.get("blocking_notes", [])
            x["docs"] = [doc_dict(doc) for doc in d["docs_map"].get(n.id, [])]
            return x

        open_tasks = []
        for n, band in zip(d["open"], d["bands"]):
            x = enrich(n)
            x["band"] = band
            open_tasks.append(x)
        all_docs = [doc_dict(doc) for docs in d["docs_map"].values() for doc in docs]
        return {
            "stats": d["stats"],
            "labels": crud.URGENCY_LABELS,
            "open": open_tasks,
            "done": [enrich(n) for n in d["done"]],
            "plain": [enrich(n) for n in d["plain"]],
            "meetings": [{"note_id": n.id, "date": n.created_at.date().isoformat(), "cliente": n.cliente,
                          "project": n.project, **meeting_svc.summary(n.content)} for n in d["meetings"]],
            "links": [link_dict(l) for l in d["links"]],
            "docs": sorted(all_docs, key=lambda x: x["created_at"], reverse=True)[:15],
            "absences": team.absences_for_project_scope(session, ctx, cliente or None, project or None),
            "decisions": crud.get_decisions(session, ctx=ctx, cliente=cliente or None, project=project or None,
                                            no_cliente=no_cliente, no_project=no_project, limit=15),
        }


@router.get("/api/hub/report")
async def api_hub_report(request: Request, cliente: Optional[str] = Query(None),
                         project: Optional[str] = Query(None),
                         no_cliente: bool = Query(False), no_project: bool = Query(False),
                         days: int = Query(7, ge=1, le=92),
                         sections: str = Query(",".join(SECTIONS)),
                         updates: bool = Query(True)):
    """Report di avanzamento (Markdown) per un cliente/progetto: esportabile in DOCX/PDF
    dall'export dell'Editor, dopo averlo eventualmente ritoccato."""
    ctx = get_ctx(request)
    chosen = tuple(s for s in sections.split(",") if s in SECTIONS)
    with get_session() as session:
        r = build_report(session, ctx, cliente or None, project or None, no_cliente, no_project,
                         days, chosen, include_updates=updates)
    safe = re.sub(r"[^\w]+", "_", r["scope"]).strip("_")
    return {"markdown": r["markdown"], "filename": f"Avanzamento_{safe}_{date.today().isoformat()}"}


@router.get("/api/decisions")
async def api_decisions(request: Request, cliente: Optional[str] = Query(None),
                        project: Optional[str] = Query(None), limit: int = Query(50, ge=1, le=200)):
    """Registro delle decisioni prese nei meeting (opzionalmente di un cliente/progetto)."""
    ctx = get_ctx(request)
    with get_session() as session:
        return crud.get_decisions(session, ctx=ctx, cliente=cliente or None, project=project or None, limit=limit)
