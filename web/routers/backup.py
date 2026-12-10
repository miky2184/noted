import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from starlette.background import BackgroundTask

from db.snapshot import create_snapshot
from web.services.auto_backup import backup_overview, run_auto_backup
from web.services.backup_service import (
    database_path,
    export_json_data,
    json_backup_filename,
    restore_json_data,
    restore_sqlite_bytes,
    sqlite_backup_filename,
)


router = APIRouter()


@router.get("/api/backup/db")
async def api_backup_db():
    path = database_path()
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Database non trovato: {path}")
    filename = sqlite_backup_filename()
    # Snapshot coerente, non il file grezzo: con la modalità WAL il file principale
    # da solo può non contenere le ultime modifiche.
    tmp_dir = Path(tempfile.mkdtemp(prefix="noted_dl_"))
    snap = tmp_dir / filename
    try:
        create_snapshot(path, snap)
    except Exception as exc:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Backup non riuscito: {exc}") from exc
    return FileResponse(
        snap,
        media_type="application/octet-stream",
        filename=filename,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        background=BackgroundTask(shutil.rmtree, tmp_dir, ignore_errors=True),
    )


@router.get("/api/backup/auto")
async def api_auto_backup_status():
    return backup_overview()


@router.post("/api/backup/auto/run")
async def api_auto_backup_run():
    """Crea subito una copia (sostituisce quella di oggi)."""
    result = run_auto_backup(force=True)
    if result["status"] == "error":
        raise HTTPException(status_code=500, detail=f"Backup non riuscito: {result['error']}")
    return {**result, **backup_overview()}


@router.post("/api/restore/db")
async def api_restore_db(request: Request):
    body = await request.body()
    try:
        backup_path = restore_sqlite_bytes(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "backup_path": str(backup_path) if backup_path else None}


@router.post("/api/restore/json")
async def api_restore_json(request: Request):
    body = await request.json()
    try:
        restore_json_data(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/api/backup/json")
async def api_backup_json():
    filename = json_backup_filename()
    return JSONResponse(
        content=export_json_data(),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
