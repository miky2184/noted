import copy
import json
import os
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

try:
    import fcntl
except ImportError:          # Windows: nessun blocco tra processi (resta la scrittura atomica)
    fcntl = None


def _config_path() -> Path:
    from db.paths import config_path
    return config_path()


def _read() -> dict:
    p = _config_path()
    if p.exists():
        try:
            data = json.loads(p.read_text())
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


class _Config(dict):
    """Configurazione letta da disco; ricorda com'era alla lettura, così _save può applicare
    SOLO le chiavi cambiate sopra la versione più recente su disco."""

    def __init__(self, data: dict):
        super().__init__(data)
        self._orig = copy.deepcopy(data)


def _load() -> dict:
    return _Config(_read())


@contextmanager
def _file_lock():
    """Blocco tra processi (app web, tray, CLI) e tra thread (backup orario) sul file di configurazione."""
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        yield
        return
    with open(path.with_name(path.name + ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


_MISSING = object()


def _save(data: dict) -> None:
    """Salva le modifiche. Ogni setter fa "leggi → modifica → salva": se nel frattempo un altro
    processo/thread ha scritto altre chiavi (es. stato del backup, notifiche, sollecito inviato),
    una scrittura dell'intero dizionario le cancellerebbe. Qui si rilegge il file sotto blocco e si
    applicano solo le chiavi realmente cambiate; la scrittura è atomica (file temporaneo + rename)."""
    p = _config_path()
    with _file_lock():
        orig = getattr(data, "_orig", None)
        if orig is None:
            merged = dict(data)
        else:
            merged = _read()
            for key in set(orig) | set(data):
                new, old = data.get(key, _MISSING), orig.get(key, _MISSING)
                if new != old:
                    if new is _MISSING:
                        merged.pop(key, None)
                    else:
                        merged[key] = new
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(merged, indent=2))
        os.replace(tmp, p)


def get_port() -> int:
    return int(_load().get("port", 7979))


def set_port(port: int) -> None:
    data = _load()
    data["port"] = port
    _save(data)


def get_schedule() -> dict | None:
    return _load().get("schedule")


def get_scheduler_status() -> dict | None:
    return _load().get("scheduler_status")


def set_scheduler_status(ok: bool, error: str | None = None) -> None:
    from datetime import datetime
    data = _load()
    data["scheduler_status"] = {
        "ok": ok,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "error": error,
    }
    _save(data)


def get_doc_root() -> str:
    from pathlib import Path
    default = str(Path.home() / "Documents" / "noted")
    return _load().get("doc_root", default)


def set_doc_root(path: str) -> None:
    data = _load()
    data["doc_root"] = path
    _save(data)


def get_ollama_url() -> str:
    return _load().get("ollama_url", "http://localhost:11434")

def set_ollama_url(url: str) -> None:
    from ai.llm import is_local_url
    if not is_local_url(url):
        raise ValueError("L'endpoint LLM deve essere locale (localhost o rete privata)")
    data = _load(); data["ollama_url"] = url.rstrip("/"); _save(data)

def get_ollama_model() -> str:
    return _load().get("ollama_model", "llama3.2")

def set_ollama_model(model: str) -> None:
    data = _load(); data["ollama_model"] = model; _save(data)


def get_ollama_num_ctx() -> int:
    """Finestra di contesto richiesta a Ollama. Il default di Ollama (4096)
    tronca in silenzio i prompt lunghi (recap di giornate piene, Q&A)."""
    return int(_load().get("ollama_num_ctx", 8192))


def get_update_check_enabled() -> bool:
    """Controllo aggiornamenti su GitHub: chiamata di rete in uscita, quindi
    disattivato di default (opt-in)."""
    return bool(_load().get("update_check_enabled", False))


def get_auto_backup_enabled() -> bool:
    return bool(_load().get("auto_backup_enabled", True))


def get_backup_keep() -> int:
    """Quante copie giornaliere automatiche conservare."""
    return max(1, int(_load().get("backup_keep", 14)))


def get_backup_status() -> dict | None:
    return _load().get("backup_status")


def set_backup_status(ok: bool, file: str | None = None, size: int | None = None,
                      error: str | None = None) -> None:
    from datetime import datetime
    data = _load()
    data["backup_status"] = {"ok": ok, "ts": datetime.now().isoformat(timespec="seconds"),
                             "file": file, "size": size, "error": error}
    _save(data)


_NOTIFY_DEFAULTS = {"enabled": True, "time": "09:15", "days": [0, 1, 2, 3, 4]}   # lun–ven


def get_notify_config() -> dict:
    """Notifiche del riepilogo mattutino (menu bar). I valori non validi nel file tornano ai default."""
    import re
    stored = _load().get("notifications") or {}
    cfg = dict(_NOTIFY_DEFAULTS)
    if isinstance(stored.get("enabled"), bool):
        cfg["enabled"] = stored["enabled"]
    if isinstance(stored.get("time"), str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", stored["time"]):
        cfg["time"] = stored["time"]
    days = stored.get("days")
    if isinstance(days, list) and days and all(isinstance(d, int) and 0 <= d <= 6 for d in days):
        cfg["days"] = sorted(set(days))
    return cfg


def set_notify_config(enabled: bool | None = None, time: str | None = None, days: list[int] | None = None) -> dict:
    import re
    data = _load()
    cfg = get_notify_config()
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    if time is not None:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
            raise ValueError("Orario non valido (usa HH:MM)")
        cfg["time"] = time
    if days is not None:
        if not days or not all(isinstance(d, int) and 0 <= d <= 6 for d in days):
            raise ValueError("Giorni non validi (0=lun … 6=dom)")
        cfg["days"] = sorted(set(days))
    data["notifications"] = cfg
    _save(data)
    return cfg


def get_notify_last() -> str | None:
    """Data (YYYY-MM-DD) dell'ultimo riepilogo mandato: evita di ripeterlo più volte nello stesso giorno."""
    return _load().get("notify_last")


def set_notify_last(day_iso: str) -> None:
    data = _load()
    data["notify_last"] = day_iso
    _save(data)


def claim_notify_day(day_iso: str) -> bool:
    """Prenota il riepilogo di `day_iso`: True solo per il primo che lo chiede, anche se due processi
    (es. due tray) controllano nello stesso istante. Controllo e scrittura avvengono sotto lo stesso blocco."""
    path = _config_path()
    with _file_lock():
        data = _read()
        if data.get("notify_last") == day_iso:
            return False
        data["notify_last"] = day_iso
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, path)
        return True


def get_fiscal_year_start_month() -> int:
    """Mese di inizio dell'anno fiscale (1-12). Default 9 (settembre, come in
    Accenture) — configurabile perché non è universale (altri usano l'anno
    solare, mese 1)."""
    return int(_load().get("fiscal_year_start_month", 9))


def set_fiscal_year_start_month(month: int) -> None:
    data = _load()
    data["fiscal_year_start_month"] = month
    _save(data)


def fiscal_year_bounds(d: date, start_month: int) -> tuple[date, date]:
    """Inizio/fine dell'anno fiscale che contiene `d`, dato il mese di inizio
    configurato. Con start_month=1 coincide con l'anno solare — nessun caso
    speciale: è la stessa formula, solo con l'offset a zero."""
    if d.month >= start_month:
        start = date(d.year, start_month, 1)
        end = date(d.year + 1, start_month, 1) - timedelta(days=1)
    else:
        start = date(d.year - 1, start_month, 1)
        end = date(d.year, start_month, 1) - timedelta(days=1)
    return start, end


def get_current_fiscal_year_bounds() -> tuple[date, date]:
    return fiscal_year_bounds(date.today(), get_fiscal_year_start_month())


def get_favorite_ctx() -> str:
    return _load().get("favorite_ctx", "default")


def set_favorite_ctx(name: str) -> None:
    data = _load()
    data["favorite_ctx"] = name.strip().lower()
    _save(data)


def get_api_token() -> str:
    """Shared secret required by every /api/* request (see web/auth.py).

    Override with the NOTED_API_TOKEN env var (e.g. for tests or advanced
    setups); otherwise a token is generated once and persisted in the app
    config so it survives restarts.
    """
    import os
    env_token = os.environ.get("NOTED_API_TOKEN")
    if env_token:
        return env_token.strip()
    data = _load()
    token = data.get("api_token")
    if not token:
        token = _new_token()
        data["api_token"] = token
        _save(data)
    return token


def regenerate_api_token() -> str:
    """Rotate the API token — invalidates every device currently paired.

    A no-op when NOTED_API_TOKEN is set: the env var always wins in
    get_api_token(), so persisting a new random token here would be silently
    ignored and would only mislead whoever reads the "regenerated" value.
    """
    import os
    if os.environ.get("NOTED_API_TOKEN"):
        return get_api_token()
    data = _load()
    token = _new_token()
    data["api_token"] = token
    _save(data)
    return token


def _new_token() -> str:
    import secrets
    return secrets.token_urlsafe(32)


def set_schedule(time_str: str | None, days: list[int] | None, recap_type: str = "daily") -> None:
    data = _load()
    if time_str is None:
        data.pop("schedule", None)
    else:
        data["schedule"] = {"time": time_str, "days": days if days is not None else [0, 1, 2, 3, 4], "type": recap_type}
    _save(data)


# ── Chiusure ufficio (festività, ponti) ───────────────────────────────────────
# Valgono per tutta l'app (non per contesto) e si vedono come fascia grigia nel Gantt.

def get_closures() -> list[dict]:
    out = []
    for c in _load().get("closures") or []:
        try:
            start = date.fromisoformat(c["start_date"]); end = date.fromisoformat(c["end_date"])
        except (KeyError, TypeError, ValueError):
            continue
        if end >= start and isinstance(c.get("id"), str):
            out.append({"id": c["id"], "start_date": start.isoformat(), "end_date": end.isoformat(),
                        "label": str(c.get("label") or "Chiusura uffici")[:60]})
    return sorted(out, key=lambda c: c["start_date"])


def add_closure(start_date: str, end_date: str | None, label: str | None) -> dict:
    import uuid
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date) if end_date else start
    except ValueError:
        raise ValueError("Date non valide (usa AAAA-MM-GG)")
    if end < start:
        raise ValueError("La data di fine è prima dell'inizio")
    item = {"id": uuid.uuid4().hex[:10], "start_date": start.isoformat(), "end_date": end.isoformat(),
            "label": (label or "").strip()[:60] or "Chiusura uffici"}
    data = _load()
    data["closures"] = [*(data.get("closures") or []), item]
    _save(data)
    return item


def remove_closure(closure_id: str) -> bool:
    data = _load()
    cur = data.get("closures") or []
    kept = [c for c in cur if c.get("id") != closure_id]
    if len(kept) == len(cur):
        return False
    data["closures"] = kept
    _save(data)
    return True


def _easter(year: int) -> date:
    """Pasqua (calendario gregoriano, algoritmo di Meeus/Jones/Butcher)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def italian_holidays(year: int) -> list[tuple[date, str]]:
    """Festività nazionali italiane dell'anno (la Pasqua cade di domenica: c'è solo Pasquetta)."""
    return [
        (date(year, 1, 1), "Capodanno"), (date(year, 1, 6), "Epifania"),
        (_easter(year) + timedelta(days=1), "Pasquetta"),
        (date(year, 4, 25), "Liberazione"), (date(year, 5, 1), "Festa del Lavoro"),
        (date(year, 6, 2), "Festa della Repubblica"), (date(year, 8, 15), "Ferragosto"),
        (date(year, 11, 1), "Ognissanti"), (date(year, 12, 8), "Immacolata"),
        (date(year, 12, 25), "Natale"), (date(year, 12, 26), "Santo Stefano"),
    ]


def add_italian_holidays(year: int) -> int:
    """Aggiunge le festività nazionali dell'anno come chiusure; salta i giorni già coperti da una
    chiusura esistente. Ritorna quante ne ha aggiunte."""
    covered = set()
    for c in get_closures():
        d, end = date.fromisoformat(c["start_date"]), date.fromisoformat(c["end_date"])
        while d <= end:
            covered.add(d); d += timedelta(days=1)
    added = 0
    for day, label in italian_holidays(year):
        if day not in covered:
            add_closure(day.isoformat(), None, label)
            added += 1
    return added
