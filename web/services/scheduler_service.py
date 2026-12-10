import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

from db import crud
from db.engine import get_session
from web.services.recap_service import generate_scheduled_recap


_LOG_FILE = Path("~/.noted/scheduler.log").expanduser()
_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)     # su una macchina nuova la cartella non esiste: l'app non partiva

logging.basicConfig(
    filename=_LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
_log = logging.getLogger("noted.scheduler")


def _do_scheduled_recap():
    """Generate today's recap for every context that has notes and no recap yet."""
    from db.config import get_schedule, set_scheduler_status
    schedule = get_schedule()
    recap_type = schedule.get("type", "daily") if schedule else "daily"
    _log.info("Scheduler avviato (type=%s)", recap_type)

    with get_session() as session:
        contexts = crud.get_contexts(session)

    for ctx_obj in contexts:
        ctx = ctx_obj.name
        try:
            saved, notes_count = generate_scheduled_recap(ctx, recap_type)
            if saved:
                _log.info("ctx=%s: recap salvato (%d note)", ctx, notes_count)
            else:
                _log.info("ctx=%s: nessun recap da generare, skip", ctx)
        except Exception as exc:
            _log.error("ctx=%s: errore — %s", ctx, exc)
            set_scheduler_status(ok=False, error=str(exc))
            return

    set_scheduler_status(ok=True)


async def _scheduler_loop():
    from db.config import get_schedule
    schedule = get_schedule()
    if schedule:
        now = datetime.now()
        h, m = map(int, schedule["time"].split(":"))
        if now.weekday() in schedule["days"] and (now.hour > h or (now.hour == h and now.minute >= m)):
            await asyncio.get_event_loop().run_in_executor(None, _do_scheduled_recap)

    while True:
        await asyncio.sleep(60 - datetime.now().second)
        schedule = get_schedule()
        if not schedule:
            continue
        now = datetime.now()
        h, m = map(int, schedule["time"].split(":"))
        if now.weekday() in schedule["days"] and now.hour == h and now.minute == m:
            await asyncio.get_event_loop().run_in_executor(None, _do_scheduled_recap)


async def _backup_loop():
    """All'avvio e poi ogni ora: crea la copia di oggi se manca (altrimenti non fa nulla).
    L'ora di controllo evita di perdere il giorno se l'app resta aperta a cavallo di mezzanotte."""
    from web.services.auto_backup import run_auto_backup
    loop = asyncio.get_event_loop()
    while True:
        await loop.run_in_executor(None, run_auto_backup)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app):
    tasks = [asyncio.create_task(_scheduler_loop()), asyncio.create_task(_backup_loop())]
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
