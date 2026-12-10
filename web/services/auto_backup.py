"""Backup automatico giornaliero del database (copia coerente + verifica + rotazione)."""
import logging
import threading
from datetime import date
from pathlib import Path

from db import snapshot
from db.config import (get_auto_backup_enabled, get_backup_keep, get_backup_status,
                       set_backup_status)
from web.services.backup_service import database_path

_log = logging.getLogger("noted.backup")
_lock = threading.Lock()   # un solo backup alla volta (ciclo orario + "Esegui ora")


def backup_dir() -> Path:
    return snapshot.backups_dir(database_path())


def run_auto_backup(force: bool = False) -> dict:
    """Crea la copia di oggi se non c'è già (o sempre, con force). Non solleva mai:
    l'esito (anche un errore) è registrato in config e restituito."""
    if not get_auto_backup_enabled() and not force:
        return {"status": "disabled"}
    with _lock:
        return _run_locked(force)


def _run_locked(force: bool) -> dict:
    try:
        src = database_path()
        dest = backup_dir() / snapshot.auto_backup_name(date.today())
        if dest.exists() and not force:
            return {"status": "skipped", "file": dest.name}
        size = snapshot.create_snapshot(src, dest)
        removed = snapshot.prune(backup_dir(), get_backup_keep())
        set_backup_status(True, file=dest.name, size=size)
        _log.info("Backup creato: %s (%d byte), eliminati %d vecchi", dest.name, size, len(removed))
        return {"status": "created", "file": dest.name, "size": size, "removed": removed}
    except Exception as exc:
        _log.error("Backup automatico fallito: %s", exc)
        set_backup_status(False, error=str(exc))
        return {"status": "error", "error": str(exc)}


def backup_overview() -> dict:
    return {
        "enabled": get_auto_backup_enabled(),
        "keep": get_backup_keep(),
        "directory": str(backup_dir()),
        "last": get_backup_status(),
        "backups": snapshot.list_backups(backup_dir()),
    }
