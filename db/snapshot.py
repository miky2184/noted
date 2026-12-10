"""Copie di sicurezza coerenti del database SQLite.

Usa l'API di backup di SQLite (non una semplice copia del file): con la
modalità WAL una copia "a freddo" può perdere le ultime modifiche o risultare
incoerente mentre l'app scrive. La copia viene poi verificata con
integrity_check; se non è valida viene scartata.
"""
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

AUTO_RE = re.compile(r"^noted_auto_(\d{4}-\d{2}-\d{2})\.db$")
PRE_MIGRATION_RE = re.compile(r"^noted_pre_migration_.*\.db$")


def create_snapshot(src: Path, dest: Path) -> int:
    """Copia coerente e verificata di `src` in `dest`. Ritorna la dimensione in byte.
    Scrive su un file temporaneo e lo rinomina solo a verifica riuscita."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    # nome temporaneo unico: due backup contemporanei non devono toccare lo stesso file
    tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        # connessione normale (non mode=ro): un database WAL a riposo, senza i file
        # -wal/-shm, non si apre in sola lettura; il backup non modifica comunque i dati
        with closing(sqlite3.connect(src)) as s, closing(sqlite3.connect(tmp)) as d:
            s.backup(d)
            # la copia deve essere un file unico e autosufficiente: senza questo eredita
            # la modalità WAL e si porta dietro file -wal/-shm da spostare insieme
            d.execute("PRAGMA journal_mode=DELETE")
            result = d.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError("integrity_check fallito sulla copia")
        tmp.replace(dest)
        return dest.stat().st_size
    finally:
        tmp.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm"):
            tmp.with_name(tmp.name + suffix).unlink(missing_ok=True)


def backups_dir(db_file: Path) -> Path:
    return db_file.parent / "backups"


def auto_backup_name(day: date) -> str:
    return f"noted_auto_{day.isoformat()}.db"


def prune(directory: Path, keep: int) -> list[str]:
    """Tiene le ultime `keep` copie giornaliere (per data nel nome); ritorna i file eliminati."""
    dated = sorted((m.group(1), p) for p in directory.glob("noted_auto_*.db")
                   if (m := AUTO_RE.match(p.name)))
    removed = []
    for _, path in dated[:-keep] if keep > 0 else dated:
        path.unlink(missing_ok=True)
        removed.append(path.name)
    return removed


def prune_pre_migration(directory: Path, keep: int = 3) -> None:
    files = sorted((p for p in directory.glob("noted_pre_migration_*.db") if PRE_MIGRATION_RE.match(p.name)),
                   key=lambda p: p.stat().st_mtime)
    for p in files[:-keep]:
        p.unlink(missing_ok=True)


def list_backups(directory: Path) -> list[dict]:
    if not directory.exists():
        return []
    rows = []
    for p in directory.glob("noted_*.db"):
        kind = "auto" if AUTO_RE.match(p.name) else "pre_migration" if PRE_MIGRATION_RE.match(p.name) else None
        if kind:
            st = p.stat()
            rows.append({"name": p.name, "kind": kind, "size": st.st_size,
                         "created": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return sorted(rows, key=lambda r: r["created"], reverse=True)
