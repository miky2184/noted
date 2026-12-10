from collections.abc import Iterator
from datetime import date
from typing import Optional

from ai import llm
from ai.recap import deterministic_recap, stream_recap
from ai.recap_facts import RecapFacts, build_facts
from db import crud
from db.engine import get_session


class RecapError(Exception):
    status_code = 500


class LLMUnavailableError(RecapError):
    status_code = 503


class NoNotesError(RecapError):
    status_code = 404


def ensure_llm() -> None:
    """Verifica che l'LLM locale (Ollama) risponda prima di avviare un'operazione AI."""
    try:
        llm.check_available()
    except llm.LLMError as exc:
        raise LLMUnavailableError(str(exc)) from exc


def _llm_up() -> bool:
    try:
        llm.check_available()
        return True
    except llm.LLMError:
        return False


def _facts(ctx: str, kind: str, day: Optional[date] = None) -> RecapFacts:
    with get_session() as session:
        facts = build_facts(session, ctx, kind, day)
    if facts.is_empty():
        raise NoNotesError("Nessuna attività registrata oggi" if kind == "daily" else "Nessuna attività negli ultimi 7 giorni")
    return facts


def _save(ctx: str, facts: RecapFacts, summary: str) -> None:
    with get_session() as session:
        crud.save_recap(session, summary=summary, notes_count=facts.count(), recap_date=facts.end, ctx=ctx)


def _stream(ctx: str, kind: str, day: Optional[date] = None) -> Iterator[str]:
    facts = _facts(ctx, kind, day)          # solleva NoNotesError prima di aprire lo stream
    use_ai = _llm_up()

    def generate() -> Iterator[str]:
        chunks: list[str] = []
        if use_ai:
            try:
                for chunk in stream_recap(facts):
                    chunks.append(chunk)
                    yield chunk
            except llm.LLMError as exc:
                yield f"\n\n⚠️ {exc}"
                return                       # un recap interrotto non si salva
        else:
            text = deterministic_recap(facts)
            chunks.append(text)
            yield text
        _save(ctx, facts, "".join(chunks))

    return generate()


def stream_daily_recap(ctx: str, day: Optional[date] = None) -> Iterator[str]:
    return _stream(ctx, "daily", day)


def stream_weekly_recap(ctx: str) -> Iterator[str]:
    return _stream(ctx, "weekly")


def generate_scheduled_recap(ctx: str, recap_type: str) -> tuple[bool, int]:
    """Recap automatico (scheduler): ritorna (salvato, numero di elementi). Con Ollama spento salva
    comunque i fatti, senza elaborazione AI."""
    kind = "weekly" if recap_type == "weekly" else "daily"
    with get_session() as session:
        if crud.get_recap(session, day=date.today(), ctx=ctx):
            return False, 0
        facts = build_facts(session, ctx, kind)
    if facts.is_empty():
        return False, 0
    summary = "".join(stream_recap(facts)) if _llm_up() else deterministic_recap(facts)
    _save(ctx, facts, summary)
    return True, facts.count()
