import sys
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).parent.parent))

from db import crud
from db.engine import get_session, init_db
from web.auth import token_auth_middleware
from web.deps import get_ctx, templates
from web.routers import assistant, backup, hub, links, meetings, quick, team, contexts, docs, editor, gantt, notes, recaps, settings, voice, ollama, version
from web.services.scheduler_service import lifespan


_STATIC = Path(__file__).parent / "static"
app = FastAPI(title="noted dashboard", lifespan=lifespan)
app.middleware("http")(token_auth_middleware)


@app.on_event("startup")
async def _startup_update_check():
    import asyncio

    async def _check():
        try:
            loop = asyncio.get_event_loop()
            from web.routers.version import check_for_update
            await loop.run_in_executor(None, check_for_update)
        except Exception:
            pass

    asyncio.create_task(_check())
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

init_db()

app.include_router(contexts.router)
app.include_router(notes.router)
app.include_router(settings.router)
app.include_router(docs.router)
app.include_router(gantt.router)
app.include_router(recaps.router)
app.include_router(backup.router)
app.include_router(voice.router)
app.include_router(ollama.router)
app.include_router(editor.router)
app.include_router(version.router)
app.include_router(assistant.router)
app.include_router(links.router)
app.include_router(quick.router)
app.include_router(hub.router)
app.include_router(meetings.router)
app.include_router(team.router)


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, tag: str = "", project: str = ""):
    ctx = get_ctx(request)
    with get_session() as session:
        contexts_ = crud.get_contexts(session)
        notes_ = crud.get_notes(session, day=date.today(), tag=tag or None,
                                project=project or None, ctx=ctx, limit=50)
        recap = crud.get_recap(session, day=date.today(), ctx=ctx)
        recent_recaps = crud.get_recent_recaps(session, ctx=ctx)

    return templates.TemplateResponse(request, "index.html", {
        "notes": notes_,
        "recap": recap,
        "recent_recaps": recent_recaps,
        "today": date.today(),
        "filter_tag": tag,
        "filter_project": project,
        "contexts": [{"id": c.id, "name": c.name} for c in contexts_],
        "active_ctx": ctx,
        # cache-busting: dopo un aggiornamento il browser non serve JS/CSS vecchi
        "asset_v": int(max(f.stat().st_mtime for f in (_STATIC / "js" / "app.js", _STATIC / "css" / "app.css"))),
    })
