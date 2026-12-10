import asyncio
import mimetypes
import os
import shutil
import sys
import time
from datetime import date
from functools import partial
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlmodel import select

from db import crud
from db.engine import get_session
from db.models import Document
from web.deps import doc_dict, get_ctx
from web.services.document_service import (
    DEPTH_LIMITS, MAX_DOCS, MAX_IMAGE_BYTES, MAX_UPLOAD_BYTES, extract_text, open_path,
)


router = APIRouter()


def _safe_doc_path(doc_root: Path, rel_path: str) -> Path:
    """Resolve a Document.rel_path under doc_root, refusing anything that
    escapes it (``../..``, absolute paths, symlink tricks, …).

    Used by every endpoint that opens/serves/deletes a document on disk —
    keep this as the single place that decides a path is safe.
    """
    fp = (doc_root / rel_path).resolve()
    try:
        fp.relative_to(doc_root.resolve())
    except ValueError:
        raise HTTPException(status_code=403, detail="Percorso non valido")
    return fp


# ── Documents ─────────────────────────────────────────────────────────────────

@router.post("/api/notes/{note_id}/docs", status_code=201)
async def api_upload_doc(note_id: int, request: Request, file: UploadFile = File(...)):
    import hashlib, mimetypes, re
    from db.config import get_doc_root

    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413,
            detail=f"File troppo grande (max {MAX_UPLOAD_BYTES // 1_048_576} MB)")

    with get_session() as session:
        note = session.get(crud.Note, note_id)
        if not note:
            raise HTTPException(status_code=404, detail="Nota non trovata")
        project = note.project
        ctx = note.context or "default"

    doc_root = Path(get_doc_root()).expanduser()

    ctx_slug  = re.sub(r'[^a-z0-9\-]', '_', ctx.lower()).strip('_') or 'default'
    proj_slug = re.sub(r'[^a-z0-9\-]', '_', (project or '').lower()).strip('_') or '_inbox'

    today_str = date.today().strftime('%Y%m%d')
    safe_name = re.sub(r'[^\w.\- ]', '_', file.filename or 'file')

    dest_dir = doc_root / ctx_slug / proj_slug
    dest_dir.mkdir(parents=True, exist_ok=True)

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413,
            detail=f"File troppo grande (max {MAX_UPLOAD_BYTES // 1_048_576} MB)")
    sha256 = hashlib.sha256(content).hexdigest()

    dest_name = f"{today_str}_{safe_name}"
    dest_path = dest_dir / dest_name
    if dest_path.exists():
        stem = Path(safe_name).stem
        suffix = Path(safe_name).suffix
        dest_name = f"{today_str}_{stem}_{sha256[:6]}{suffix}"
        dest_path = dest_dir / dest_name

    dest_path.write_bytes(content)

    rel_path = f"{ctx_slug}/{proj_slug}/{dest_name}"
    mime = file.content_type or mimetypes.guess_type(file.filename or "")[0]

    with get_session() as session:
        doc = crud.add_document(session, note_id=note_id, rel_path=rel_path,
                                orig_name=file.filename or safe_name,
                                mime_type=mime, size_bytes=len(content), sha256=sha256)
    return doc_dict(doc)


@router.get("/api/notes/{note_id}/docs")
async def api_get_docs(note_id: int):
    with get_session() as session:
        docs = crud.get_docs_for_note(session, note_id)
    return [doc_dict(d) for d in docs]


def _trash_dir() -> Path:
    return Path(os.environ.get("NOTED_TRASH_DIR") or (Path.home() / ".Trash"))


def _discard_file(fp: Path) -> str:
    """Toglie il file dalla cartella documenti. Su macOS lo sposta nel Cestino (recuperabile da lì:
    può essere un originale dell'utente); altrove lo elimina. Solleva OSError se non riesce.
    Ritorna una descrizione di cosa è successo."""
    if sys.platform != "darwin":
        fp.unlink()
        return "eliminato dal disco"
    trash = _trash_dir()
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / fp.name
    if dest.exists():
        dest = trash / f"{fp.stem} {time.strftime('%H.%M.%S')}{fp.suffix}"
    shutil.move(str(fp), str(dest))
    return "spostato nel Cestino"


# Va dichiarato PRIMA di /api/docs/{doc_id}: altrimenti "by-path" verrebbe letto come un id.
@router.delete("/api/docs/by-path")
async def api_delete_doc_by_path(rel_path: str):
    """Elimina un file trovato nella cartella documenti (non allegato a nessuna nota).
    Se per quel percorso esistono anche allegati, vengono tolti anch'essi (il file non c'è più)."""
    from db.config import get_doc_root
    fp = _safe_doc_path(Path(get_doc_root()).expanduser(), rel_path)
    if not fp.is_file():
        raise HTTPException(status_code=404, detail="File non trovato sul disco")
    try:
        result = _discard_file(fp)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Impossibile rimuovere il file: {exc}") from exc
    with get_session() as session:
        for d in session.exec(select(Document).where(Document.rel_path == rel_path)).all():
            session.delete(d)
        session.commit()
    return {"file_removed": True, "detail": result}


@router.delete("/api/docs/{doc_id}")
async def api_delete_doc(doc_id: int, remove_file: bool = False):
    """Elimina l'allegato. Con remove_file toglie anche il file dalla cartella documenti (su Mac:
    Cestino) — salvo che un altro allegato punti allo stesso file. Prima il file, poi il record:
    se il file non si può rimuovere l'allegato resta e l'errore è esplicito."""
    from db.config import get_doc_root
    with get_session() as session:
        doc = session.get(Document, doc_id)
        if not doc:
            raise HTTPException(status_code=404)
        shared = session.exec(select(Document).where(Document.rel_path == doc.rel_path, Document.id != doc_id)).first()
        rel_path = doc.rel_path
    file_removed, detail = False, "file non toccato"
    if remove_file:
        fp = _safe_doc_path(Path(get_doc_root()).expanduser(), rel_path)
        if shared:
            detail = "il file è usato anche da un altro allegato: è rimasto sul disco"
        elif not fp.is_file():
            detail = "il file non era più sul disco"
        else:
            try:
                detail = _discard_file(fp)
                file_removed = True
            except OSError as exc:
                raise HTTPException(status_code=500, detail=f"Impossibile rimuovere il file: {exc}") from exc
    with get_session() as session:
        crud.delete_document(session, doc_id)
    return {"file_removed": file_removed, "detail": detail}


@router.post("/api/docs/open-path")
async def api_open_doc_path(body: dict):
    """Apre con l'app predefinita un file della cartella documenti indicato dal suo percorso relativo
    (per i file trovati nella cartella, che non hanno un allegato)."""
    from db.config import get_doc_root
    fp = _safe_doc_path(Path(get_doc_root()).expanduser(), str(body.get("rel_path", "")))
    if not fp.is_file():
        raise HTTPException(status_code=404, detail="File non trovato sul disco")
    open_path(fp)
    return {"ok": True}


@router.post("/api/docs/{doc_id}/open")
async def api_open_doc(doc_id: int):
    from db.config import get_doc_root
    with get_session() as session:
        doc = session.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404)
    fp = _safe_doc_path(Path(get_doc_root()).expanduser(), doc.rel_path)
    if not fp.is_file():
        raise HTTPException(status_code=404, detail="File non trovato sul disco")
    open_path(fp)
    return {"ok": True}


@router.post("/api/docs/{doc_id}/open-folder")
async def api_open_doc_folder(doc_id: int):
    from db.config import get_doc_root
    with get_session() as session:
        doc = session.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404)
    folder = _safe_doc_path(Path(get_doc_root()).expanduser(), doc.rel_path).parent
    folder.mkdir(parents=True, exist_ok=True)
    open_path(folder)
    return {"ok": True}


@router.post("/api/docs/open-folder-root")
async def api_open_doc_root():
    from db.config import get_doc_root
    folder = Path(get_doc_root()).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    open_path(folder)
    return {"ok": True}


@router.get("/api/docs/{doc_id}/file")
async def api_serve_doc(doc_id: int):
    from fastapi.responses import FileResponse
    from db.config import get_doc_root
    with get_session() as session:
        doc = session.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404)
    fp = _safe_doc_path(Path(get_doc_root()).expanduser(), doc.rel_path)
    if not fp.is_file():
        raise HTTPException(status_code=404, detail="File non trovato")
    return FileResponse(str(fp), filename=doc.orig_name,
                        media_type=doc.mime_type or "application/octet-stream")


# ── Document listing ───────────────────────────────────────────────────────────

@router.get("/api/docs")
async def api_list_docs(request: Request):
    ctx = get_ctx(request)
    with get_session() as session:
        docs = crud.get_all_documents(session, ctx=ctx)
    return [doc_dict(d) for d in docs]


_SCAN_IGNORE = {".git", "__pycache__", "node_modules", ".DS_Store", "Thumbs.db"}
_SCAN_MAX_FILES = 300


@router.get("/api/docs/folder-scan")
async def api_scan_doc_folder():
    """File già presenti fisicamente in doc_root, mai caricati/allegati tramite
    noted (nessuna riga in Document) — permette di sceglierli per l'analisi
    senza doverli prima attaccare a una nota. Cambiare doc_root nelle
    impostazioni non sposta i file già allegati (v. /api/docs), ma qui sotto
    scansiona la cartella corrente per quelli che ci sono già."""
    from db.config import get_doc_root
    doc_root = Path(get_doc_root()).expanduser()
    if not doc_root.is_dir():
        return []

    with get_session() as session:
        tracked = set(session.exec(select(Document.rel_path)).all())

    results = []
    for fp in sorted(doc_root.rglob("*")):
        if len(results) >= _SCAN_MAX_FILES:
            break
        if not fp.is_file():
            continue
        rel_parts = fp.relative_to(doc_root).parts
        if any(part.startswith(".") or part in _SCAN_IGNORE for part in rel_parts):
            continue
        rel = str(fp.relative_to(doc_root))
        if rel in tracked:
            continue
        try:
            size = fp.stat().st_size
        except OSError:
            continue
        results.append({
            "rel_path": rel,
            "orig_name": fp.name,
            "mime_type": mimetypes.guess_type(fp.name)[0],
            "size_bytes": size,
        })
    return results


# ── Document analysis ──────────────────────────────────────────────────────────

_ANALYSIS_SYSTEM = """Sei un assistente che analizza documenti di lavoro e li trasforma in elementi strutturati per un'app di project management.
Rispondi SEMPRE e SOLO con JSON valido, senza testo prima o dopo."""

_ANALYSIS_USER = """Analizza questi documenti e fornisci un'analisi strutturata.

{docs_block}

Rispondi con questo JSON (tutti i campi obbligatori):
{{
  "summary": "riepilogo conciso in 3-5 frasi",
  "insights": ["insight 1", "insight 2", ...],
  "items": [
    {{
      "type": "note",
      "content": "testo della nota/todo",
      "project": "NOME_PROGETTO oppure null",
      "tags": "tag1,tag2 oppure null",
      "priority": "low|medium|high",
      "status": "todo|wip|null"
    }},
    {{
      "type": "milestone",
      "name": "nome della milestone",
      "project": "NOME_PROGETTO (obbligatorio)",
      "start_date": "YYYY-MM-DD",
      "end_date": "YYYY-MM-DD"
    }}
  ]
}}

Suggerisci solo elementi concreti e azionabili. Le date delle milestone devono essere realistiche a partire da oggi ({today})."""


class AnalyzeDocsRequest(BaseModel):
    doc_ids: list[int] = []
    folder_paths: list[str] = []  # rel_path di file trovati in doc_root via /api/docs/folder-scan
    extra_instructions: Optional[str] = None
    depth: str = "medium"  # low | medium | high


class _ScanDoc:
    """Adatta un file trovato solo su disco (non in Document) alla stessa
    forma usata dal loop di analisi sotto, senza duplicarne la logica."""
    __slots__ = ("id", "rel_path", "orig_name", "mime_type")

    def __init__(self, rel_path: str):
        self.id = None
        self.rel_path = rel_path
        self.orig_name = Path(rel_path).name
        self.mime_type = mimetypes.guess_type(self.orig_name)[0]


@router.post("/api/analyze-docs")
async def api_analyze_docs(request: Request, body: AnalyzeDocsRequest):
    import base64
    from db.config import get_doc_root
    from ai import llm

    total_selected = len(body.doc_ids) + len(body.folder_paths)
    if not total_selected:
        raise HTTPException(status_code=400, detail="Nessun documento selezionato")
    if total_selected > MAX_DOCS:
        raise HTTPException(status_code=400,
            detail=f"Massimo {MAX_DOCS} documenti per analisi (selezionati: {total_selected})")

    limits = DEPTH_LIMITS.get(body.depth, DEPTH_LIMITS["medium"])
    max_chars_per_doc = limits["chars_per_doc"]
    max_total_chars   = limits["total_chars"]
    max_tokens        = limits["max_tokens"]

    doc_root = Path(get_doc_root()).expanduser()

    with get_session() as session:
        docs = [session.get(Document, did) for did in body.doc_ids]
    docs = [d for d in docs if d]
    docs += [_ScanDoc(rel) for rel in body.folder_paths]
    if not docs:
        raise HTTPException(status_code=404, detail="Documenti non trovati")

    # Prompt testuale + eventuali immagini (usate solo da modelli Ollama con visione)
    images: list[str] = []
    docs_block_lines: list[str] = []
    total_chars = 0

    for doc in docs:
        try:
            fp = _safe_doc_path(doc_root, doc.rel_path)
        except HTTPException:
            continue
        if not fp.is_file():
            continue
        text, mode = extract_text(fp, doc.mime_type, chars_limit=max_chars_per_doc)
        if mode == "image":
            img_bytes = fp.read_bytes()
            if len(img_bytes) > MAX_IMAGE_BYTES:
                docs_block_lines.append(
                    f"--- Documento: {doc.orig_name} ---\n[immagine troppo grande, saltata]"
                )
                continue
            img_data = base64.standard_b64encode(img_bytes).decode()
            images.append(img_data)
            docs_block_lines.append(f"--- Documento: {doc.orig_name} (immagine allegata) ---")
        else:
            remaining = max_total_chars - total_chars
            if remaining <= 0:
                docs_block_lines.append(
                    f"--- Documento: {doc.orig_name} ---\n[saltato: budget testo esaurito]"
                )
                continue
            text = text[:remaining]
            total_chars += len(text)
            docs_block_lines.append(f"--- Documento: {doc.orig_name} ---\n{text or '[vuoto]'}")

    from datetime import date as _date
    today_str = _date.today().isoformat()

    extra = f"\n\nIstruzioni aggiuntive: {body.extra_instructions}" if body.extra_instructions else ""
    user_text = _ANALYSIS_USER.format(
        docs_block="\n\n".join(docs_block_lines) or "[solo immagini]",
        today=today_str,
    ) + extra

    try:
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            partial(llm.generate_json, user_text, system=_ANALYSIS_SYSTEM,
                    images=images or None, num_predict=max_tokens,
                    num_ctx=llm.ctx_for(user_text, max_tokens)),
        )
    except llm.LLMError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    # Persist analysis on the document when a single, real (uploaded) doc was
    # analysed — un file trovato solo via folder-scan non ha una riga Document
    # su cui salvare (id è None).
    if len(docs) == 1 and docs[0].id is not None:
        summary = result.get("summary", "")
        if summary:
            with get_session() as session:
                crud.update_doc_analysis(session, docs[0].id, summary)
            result["saved_to_doc"] = True

    return result
