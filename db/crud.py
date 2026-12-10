from datetime import date, datetime, timedelta, timezone
from typing import Optional
from sqlmodel import Session, select
from sqlalchemy import func, or_, and_, delete as sa_delete, update as sa_update, text
from db.models import Link, Note, NoteUpdate, Recap, GanttProject, Context, NoteDependency, Document, Client, Stream, Phase, Absence


# ── Context ────────────────────────────────────────────────────────────────────

def get_contexts(session: Session) -> list[Context]:
    return session.exec(select(Context).order_by(Context.created_at.asc())).all()

def add_context(session: Session, name: str) -> Context:
    ctx = Context(name=name.strip().lower())
    session.add(ctx)
    session.commit()
    session.refresh(ctx)
    return ctx

def rename_context(session: Session, ctx_id: int, new_name: str) -> Optional[Context]:
    ctx = session.get(Context, ctx_id)
    if not ctx:
        return None
    old_name = ctx.name
    ctx.name = new_name
    session.add(ctx)
    # cascade rename on all related rows
    for model, col in [("note", "context"), ("recap", "context"), ("ganttproject", "context")]:
        from sqlalchemy import text
        session.execute(
            text(f"UPDATE {model} SET {col} = :new WHERE {col} = :old"),
            {"new": new_name, "old": old_name},
        )
    session.commit()
    session.refresh(ctx)
    return ctx

def delete_context(session: Session, ctx_id: int) -> bool:
    ctx = session.get(Context, ctx_id)
    if not ctx or ctx.name == "default":
        return False
    ctx_name = ctx.name
    # Cascade: delete streams → gantt projects → recaps → notes
    project_ids = session.exec(
        select(GanttProject.id).where(GanttProject.context == ctx_name)
    ).all()
    if project_ids:
        session.exec(sa_delete(Stream).where(Stream.project_id.in_(project_ids)))
    session.exec(sa_delete(GanttProject).where(GanttProject.context == ctx_name))
    session.exec(sa_delete(Recap).where(Recap.context == ctx_name))
    session.exec(sa_delete(Note).where(Note.context == ctx_name))
    session.delete(ctx)
    session.commit()
    return True


# ── Notes ──────────────────────────────────────────────────────────────────────

_GANTT_COLORS = ["#818cf8", "#60a5fa", "#34d399", "#fbbf24", "#f87171",
                  "#a78bfa", "#fb923c", "#2dd4bf", "#f472b6", "#a3e635"]


def _color_for(name: str) -> str:
    return _GANTT_COLORS[sum(ord(c) for c in name) % len(_GANTT_COLORS)]


def _sync_project_client_from_note(session: Session, project: Optional[str], cliente: Optional[str], ctx: str) -> None:
    """La nota è la fonte di verità per "di chi è" un progetto: se porta sia
    `project` sia `cliente`, crea il GanttProject corrispondente se non esiste
    ancora e lo collega al Client (creandolo se serve) — niente più setup
    manuale nel Gantt, basta scrivere la nota."""
    if not project or not cliente:
        return
    proj = session.exec(
        select(GanttProject).where(GanttProject.context == ctx, GanttProject.name.ilike(project))
    ).first()
    if not proj:
        # Non creare un progetto "fantasma" per un gruppo di note ormai tutte
        # concluse (es. nota storica già "done" alla creazione, o richiamata
        # dalla riconciliazione su dati vecchi) — se il lavoro viene riaperto,
        # riportare una nota a uno stato non-done farà scattare la creazione
        # al giro successivo. Un progetto già esistente che finisce tutte le
        # sue note nel tempo resta invece da archiviare manualmente: non va
        # fatto sparire da solo senza che l'utente se ne accorga.
        statuses = session.exec(
            select(Note.status).where(
                Note.context == ctx,
                Note.project.ilike(project),
                Note.cliente.ilike(cliente),
            )
        ).all()
        if statuses and all(s == "done" for s in statuses):
            return
        proj = GanttProject(name=project, color=_color_for(project), context=ctx)
        session.add(proj)
        session.commit()
        session.refresh(proj)
    client = session.exec(
        select(Client).where(Client.context == ctx, Client.name.ilike(cliente))
    ).first()
    if not client:
        client = Client(name=cliente, context=ctx)
        session.add(client)
        session.commit()
        session.refresh(client)
    if proj.client_id != client.id:
        proj.client_id = client.id
        session.add(proj)
        session.commit()


def track_completion(note: Note, previous_status: Optional[str]) -> None:
    """Allinea completed_at al cambio di stato: impostato quando diventa "done",
    azzerato se il task viene riaperto. Chiamare DOPO aver assegnato note.status."""
    if note.status == "done" and previous_status != "done":
        note.completed_at = datetime.now(timezone.utc)
    elif note.status != "done":
        note.completed_at = None


def add_note(
    session: Session,
    content: str,
    tags: str = "",
    cliente: Optional[str] = None,
    project: Optional[str] = None,
    priority: str = "medium",
    start_date: Optional[date] = None,
    due_date: Optional[date] = None,
    status: Optional[str] = None,
    assignee: Optional[str] = None,
    ctx: str = "default",
    milestone_id: Optional[int] = None,
    stream_id: Optional[int] = None,
    followup_date: Optional[date] = None,
    recurrence: Optional[str] = None,
    created_on: Optional[date] = None,
) -> Note:
    # milestone_id (Fase) e stream_id (Stream diretto) sono mutuamente esclusivi:
    # una nota è "dentro" una Fase oppure fa lei stessa da fase per uno Stream.
    if stream_id is not None:
        milestone_id = None
    note = Note(content=content, tags=tags, cliente=cliente, project=project, priority=priority,
                start_date=start_date, due_date=due_date, status=status, assignee=assignee,
                context=ctx, milestone_id=milestone_id, stream_id=stream_id,
                followup_date=followup_date, recurrence=recurrence)
    track_completion(note, None)
    if created_on and created_on != date.today():
        # nota registrata a posteriori (es. verbale di un meeting di ieri): stessa ora di adesso, giorno scelto
        note.created_at = datetime.combine(created_on, datetime.now(timezone.utc).time(), tzinfo=timezone.utc)
    session.add(note)
    session.commit()
    session.refresh(note)
    if "meeting" not in note.tags_list():          # un meeting non fa nascere progetti nel Gantt
        _sync_project_client_from_note(session, note.project, note.cliente, ctx)
    # _sync_project_client_from_note may have committed again (creating the
    # Client / updating the GanttProject), which expires `note`'s attributes
    # (expire_on_commit) — refresh once more so it's safe to read after the
    # caller's `with get_session()` block has already closed.
    session.refresh(note)
    return note


def get_notes(
    session: Session,
    day: Optional[date] = None,
    tag: Optional[str] = None,
    project: Optional[str] = None,
    priority: Optional[str] = None,
    assignee: Optional[str] = None,
    status: Optional[str] = None,
    ctx: str = "default",
    limit: int = 50,
    include_meetings: bool = False,
) -> list[Note]:
    stmt = select(Note).where(Note.context == ctx)

    if day:
        start = datetime.combine(day, datetime.min.time()).replace(tzinfo=timezone.utc)
        end = datetime.combine(day, datetime.max.time()).replace(tzinfo=timezone.utc)
        stmt = stmt.where(Note.created_at >= start, Note.created_at <= end)

    if tag:
        stmt = stmt.where(or_(
            Note.tags == tag,
            Note.tags.ilike(f"{tag},%"),
            Note.tags.ilike(f"%,{tag}"),
            Note.tags.ilike(f"%,{tag},%"),
        ))
    if project:
        stmt = stmt.where(Note.project.ilike(project))
    if priority:
        stmt = stmt.where(Note.priority == priority)
    if assignee:
        stmt = stmt.where(Note.assignee.ilike(f"%{assignee}%"))
    if status:
        stmt = stmt.where(Note.status == status)

    # Le note di tracking auto-create per una Fase (v. add_phase) sono già
    # rappresentate dalla barra della Fase stessa nel Gantt — non devono
    # comparire nella lista note "vere" (a meno che non le si cerchi
    # esplicitamente per tag, es. per debug).
    if tag != "milestone":
        stmt = _exclude_milestone_tag(stmt)
    if not include_meetings and tag != "meeting":
        stmt = _exclude_meetings(stmt, periods=False)

    stmt = stmt.order_by(Note.created_at.desc()).limit(limit)
    return session.exec(stmt).all()


def get_notes_for_recap(session: Session, day: Optional[date] = None, ctx: str = "default") -> list[Note]:
    # il recap della giornata deve tener conto anche dei meeting (decisioni, azioni)
    return get_notes(session, day=day or date.today(), ctx=ctx, limit=200, include_meetings=True)


def edit_note(
    session: Session,
    note_id: int,
    content: Optional[str] = None,
    tags: Optional[str] = None,
    cliente: Optional[str] = None,
    clear_cliente: bool = False,
    project: Optional[str] = None,
    priority: Optional[str] = None,
    start_date: Optional[date] = None,
    clear_start: bool = False,
    due_date: Optional[date] = None,
    clear_due: bool = False,
    status: Optional[str] = None,
    clear_status: bool = False,
    assignee: Optional[str] = None,
    clear_assignee: bool = False,
    milestone_id: Optional[int] = None,
    clear_milestone: bool = False,
    stream_id: Optional[int] = None,
    clear_stream_id: bool = False,
    followup_date: Optional[date] = None,
    clear_followup: bool = False,
    recurrence: Optional[str] = None,
    clear_recurrence: bool = False,
    spawned: Optional[list] = None,
    ctx: Optional[str] = None,
) -> Optional[Note]:
    note = session.get(Note, note_id)
    if not note:
        return None
    if ctx is not None and note.context != ctx:
        return None
    if content is not None:
        note.content = content
    if tags is not None:
        note.tags = tags
    if clear_cliente:
        note.cliente = None
    elif cliente is not None:
        note.cliente = cliente or None
    if project is not None:
        note.project = project or None
    if priority is not None:
        note.priority = priority
    if clear_start:
        note.start_date = None
    elif start_date is not None:
        note.start_date = start_date
    if clear_due:
        note.due_date = None
    elif due_date is not None:
        note.due_date = due_date
    was_done = note.status == "done"
    if clear_status:
        note.status = None
    elif status is not None:
        note.status = status
    track_completion(note, "done" if was_done else None)
    if clear_recurrence:
        note.recurrence = None
    elif recurrence is not None:
        note.recurrence = recurrence
    if clear_followup:
        note.followup_date = None
    elif followup_date is not None:
        note.followup_date = followup_date
    if clear_assignee:
        note.assignee = None
    elif assignee is not None:
        note.assignee = assignee if assignee else None
    # milestone_id (Fase) e stream_id (Stream diretto) sono mutuamente esclusivi:
    # collegarne uno scollega l'altro, così una nota ha sempre una sola
    # collocazione nel Gantt.
    if clear_milestone:
        note.milestone_id = None
    elif milestone_id is not None:
        note.milestone_id = milestone_id
        note.stream_id = None
    if clear_stream_id:
        note.stream_id = None
    elif stream_id is not None:
        note.stream_id = stream_id
        note.milestone_id = None
    note.updated_at = datetime.now(timezone.utc)
    session.add(note)
    session.commit()
    session.refresh(note)
    if note.status == "done" and not was_done:
        nxt = spawn_next_occurrence(session, note)
        if nxt is not None and spawned is not None:
            spawned.append(nxt)
    if "meeting" not in note.tags_list():
        _sync_project_client_from_note(session, note.project, note.cliente, note.context)
    session.refresh(note)  # vedi commento in add_note: il sync può aver committato di nuovo
    return note


def spawn_next_occurrence(session: Session, note: Note) -> Optional[Note]:
    """Se `note` è ricorrente e appena completata, crea il task successivo (stato "da fare",
    scadenza dal calendario, stessi cliente/progetto/priorità/assegnatari). Idempotente:
    se esiste già un task aperto identico con la stessa scadenza non ne crea un secondo
    (es. chiusura → riapertura → nuova chiusura)."""
    from db.recurrence import is_valid, next_date
    if not is_valid(note.recurrence):
        return None
    today = date.today()
    due = next_date(note.recurrence, note.due_date, today)
    dup = session.exec(select(Note).where(
        Note.context == note.context, Note.content == note.content, Note.recurrence == note.recurrence,
        Note.due_date == due, Note.status.in_(_OPEN_STATUSES))).first()
    if dup:
        return dup
    shift = (due - note.due_date) if note.due_date else None      # mantiene durata e anticipo del sollecito
    nxt = Note(
        content=note.content, tags=note.tags, cliente=note.cliente, project=note.project,
        priority=note.priority, assignee=note.assignee, context=note.context,
        recurrence=note.recurrence, status="todo", due_date=due,
        start_date=(note.start_date + shift) if (shift is not None and note.start_date) else None,
        followup_date=(note.followup_date + shift) if (shift is not None and note.followup_date) else None,
        milestone_id=note.milestone_id, stream_id=note.stream_id,
    )
    session.add(nxt)
    session.commit()
    session.refresh(nxt)
    return nxt


def _exclude_milestone_tag(stmt):
    """Le note taggate "milestone" sono la nota di tracking auto-creata per uno
    Stream (v. add_stream) — sono già rappresentate dalla barra dello Stream
    stesso nel Gantt e non devono comparire come note "vere" altrove (Board,
    Attività, lista note-con-scadenza di un progetto)."""
    return stmt.where(
        ~(Note.tags == "milestone"),
        ~Note.tags.ilike("milestone,%"),
        ~Note.tags.ilike("%,milestone"),
        ~Note.tags.ilike("%,milestone,%"),
    )


def _tag_filters(tag: str):
    """Condizioni "la nota NON ha questo tag" (tags è una stringa separata da virgole)."""
    return (
        ~(Note.tags == tag),
        ~Note.tags.ilike(f"{tag},%"),
        ~Note.tags.ilike(f"%,{tag}"),
        ~Note.tags.ilike(f"%,{tag},%"),
    )


def _exclude_meetings(stmt, periods: bool = True):
    """I verbali di meeting (tag "meeting") hanno una sezione dedicata nella pagina Clienti:
    non compaiono tra le note, la Board, il Gantt né in Oggi (restano però cercabili e
    interrogabili con "Chiedi"). Anche i periodi (tag "periodo": frozen zone, UAT, ...) sono
    sfondi del Gantt e non task: fuori da Board/Gantt/Oggi, ma restano nella lista note
    (periods=False)."""
    stmt = stmt.where(*_tag_filters("meeting"))
    if periods:
        stmt = stmt.where(*_tag_filters("periodo"))
    return stmt


PERIOD_TAG = "periodo"


def _period_color(content: str) -> str:
    """Tinta del periodo dal nome: stop/freeze = rosso, test/UAT = giallo, produzione = verde."""
    t = (content or "").lower()
    if any(k in t for k in ("frozen", "freeze", "blocc", "stop", "no release", "change freeze")):
        return "#ef4444"
    if any(k in t for k in ("uat", "test", "collaudo", "staging")):
        return "#eab308"
    if any(k in t for k in ("prod", "go-live", "go live", "golive", "rilascio", "live")):
        return "#22c55e"
    return "#60a5fa"


def get_periods(session: Session, ctx: str = "default") -> list[dict]:
    """Note-periodo (tag "periodo" + data inizio + data fine) per il Gantt: sfondo verticale
    per cliente (e, se indicato, per progetto). Senza cliente valgono per tutti."""
    rows = session.exec(select(Note).where(
        Note.context == ctx, Note.start_date.is_not(None), Note.due_date.is_not(None),
        or_(Note.tags == PERIOD_TAG, Note.tags.ilike(f"{PERIOD_TAG},%"),
            Note.tags.ilike(f"%,{PERIOD_TAG}"), Note.tags.ilike(f"%,{PERIOD_TAG},%")),
    ).order_by(Note.start_date)).all()
    return [{"id": n.id, "content": n.content, "start_date": str(n.start_date), "end_date": str(n.due_date),
             "cliente": n.cliente, "project": n.project, "color": _period_color(n.content)} for n in rows]


def get_board_notes(
    session: Session,
    project: Optional[str] = None,
    cliente: Optional[str] = None,
    assignee: Optional[str] = None,
    tag: Optional[str] = None,
    priority: Optional[str] = None,
    query: Optional[str] = None,
    created_today: bool = False,
    due_filter: Optional[str] = None,
    no_project: bool = False,
    no_cliente: bool = False,
    no_tag: bool = False,
    milestone_id: Optional[int] = None,
    stream_id: Optional[int] = None,
    ctx: str = "default",
) -> list[Note]:
    stmt = select(Note).where(Note.status.isnot(None), Note.context == ctx)
    stmt = _exclude_meetings(_exclude_milestone_tag(stmt))
    stmt = _apply_board_filters(stmt, project, cliente, assignee, tag, priority, query, created_today, due_filter, no_project, no_cliente, no_tag, milestone_id, stream_id)
    stmt = stmt.order_by(Note.sort_order.asc(), Note.created_at.desc()).limit(500)
    return session.exec(stmt).all()


def get_inbox_notes(
    session: Session,
    days: int = 7,
    project: Optional[str] = None,
    cliente: Optional[str] = None,
    assignee: Optional[str] = None,
    tag: Optional[str] = None,
    priority: Optional[str] = None,
    query: Optional[str] = None,
    created_today: bool = False,
    due_filter: Optional[str] = None,
    no_project: bool = False,
    no_cliente: bool = False,
    no_tag: bool = False,
    milestone_id: Optional[int] = None,
    stream_id: Optional[int] = None,
    ctx: str = "default",
    limit: int = 50,
) -> list[Note]:
    since = datetime.combine(date.today() - timedelta(days=days), datetime.min.time()).replace(tzinfo=timezone.utc)
    stmt = (
        select(Note)
        .where(Note.status.is_(None), Note.context == ctx)
        .where(Note.created_at >= since)
    )
    stmt = _exclude_meetings(_exclude_milestone_tag(stmt))
    stmt = _apply_board_filters(stmt, project, cliente, assignee, tag, priority, query, created_today, due_filter, no_project, no_cliente, no_tag, milestone_id, stream_id)
    stmt = stmt.order_by(Note.sort_order.asc(), Note.created_at.desc()).limit(limit)
    return session.exec(stmt).all()


def _apply_board_filters(
    stmt,
    project: Optional[str] = None,
    cliente: Optional[str] = None,
    assignee: Optional[str] = None,
    tag: Optional[str] = None,
    priority: Optional[str] = None,
    query: Optional[str] = None,
    created_today: bool = False,
    due_filter: Optional[str] = None,
    no_project: bool = False,
    no_cliente: bool = False,
    no_tag: bool = False,
    milestone_id: Optional[int] = None,
    stream_id: Optional[int] = None,
):
    if milestone_id is not None:
        stmt = stmt.where(Note.milestone_id == milestone_id)
    if stream_id is not None:
        stmt = stmt.where(Note.stream_id == stream_id)
    if no_project:
        stmt = stmt.where(or_(Note.project.is_(None), Note.project == ""))
    elif project:
        stmt = stmt.where(Note.project.ilike(f"%{project}%"))
    if no_cliente:
        stmt = stmt.where(or_(Note.cliente.is_(None), Note.cliente == ""))
    elif cliente:
        stmt = stmt.where(Note.cliente.ilike(f"%{cliente}%"))
    if assignee:
        stmt = stmt.where(Note.assignee.ilike(f"%{assignee.lstrip('@')}%"))
    if no_tag:
        stmt = stmt.where(or_(Note.tags.is_(None), Note.tags == ""))
    elif tag:
        tag = tag.lstrip("#")
        stmt = stmt.where(or_(
            Note.tags == tag,
            Note.tags.ilike(f"{tag},%"),
            Note.tags.ilike(f"%,{tag}"),
            Note.tags.ilike(f"%,{tag},%"),
        ))
    if priority:
        stmt = stmt.where(Note.priority == priority)
    if query:
        q = f"%{query}%"
        stmt = stmt.where(or_(
            Note.content.ilike(q),
            Note.tags.ilike(q),
            Note.project.ilike(q),
            Note.assignee.ilike(q),
        ))
    if created_today:
        start = datetime.combine(date.today(), datetime.min.time()).replace(tzinfo=timezone.utc)
        end = datetime.combine(date.today(), datetime.max.time()).replace(tzinfo=timezone.utc)
        stmt = stmt.where(Note.created_at >= start, Note.created_at <= end)
    if due_filter == "has":
        stmt = stmt.where(Note.due_date.isnot(None))
    elif due_filter == "none":
        stmt = stmt.where(Note.due_date.is_(None))
    elif due_filter == "overdue":
        stmt = stmt.where(Note.due_date.isnot(None), Note.due_date < date.today())
    elif due_filter == "today":
        stmt = stmt.where(Note.due_date == date.today())
    elif due_filter == "week":
        stmt = stmt.where(Note.due_date.isnot(None), Note.due_date >= date.today(), Note.due_date <= date.today() + timedelta(days=7))
    elif due_filter == "fiscal_year":
        from db.config import get_current_fiscal_year_bounds
        fy_start, fy_end = get_current_fiscal_year_bounds()
        stmt = stmt.where(Note.due_date.isnot(None), Note.due_date >= fy_start, Note.due_date <= fy_end)
    return stmt


def get_notes_last_n_days(session: Session, days: int = 7, ctx: str = "default") -> list[Note]:
    since = datetime.combine(date.today() - timedelta(days=days), datetime.min.time()).replace(tzinfo=timezone.utc)
    stmt = (
        select(Note)
        .where(Note.created_at >= since, Note.context == ctx)
        .order_by(Note.created_at.asc())
        .limit(1000)
    )
    return session.exec(stmt).all()


def delete_note(session: Session, note_id: int, ctx: Optional[str] = None) -> bool:
    note = session.get(Note, note_id)
    if not note:
        return False
    if ctx is not None and note.context != ctx:
        return False
    session.exec(sa_delete(Document).where(Document.note_id == note_id))
    session.exec(sa_update(Link).where(Link.note_id == note_id).values(note_id=None))   # il link resta, scollegato
    session.exec(sa_delete(NoteUpdate).where(NoteUpdate.note_id == note_id))
    session.exec(sa_delete(NoteDependency).where(
        or_(NoteDependency.note_id == note_id, NoteDependency.blocker_id == note_id)
    ))
    session.delete(note)
    session.commit()
    return True


def get_note_for_ctx(session: Session, note_id: int, ctx: Optional[str] = None) -> Optional[Note]:
    note = session.get(Note, note_id)
    if not note:
        return None
    if ctx is not None and note.context != ctx:
        return None
    return note


def save_email_draft(session: Session, note_id: int, subject: str, body: str) -> Optional[Note]:
    note = session.get(Note, note_id)
    if not note:
        return None
    note.email_subject = subject
    note.email_body = body
    session.add(note)
    session.commit()
    session.refresh(note)
    return note


def get_due_notes(session: Session, ctx: str = "default") -> list[Note]:
    from sqlalchemy import or_
    stmt = (
        select(Note)
        .where(Note.due_date.isnot(None), Note.context == ctx)
        .where(or_(Note.status.is_(None), Note.status != 'done'))
        .order_by(Note.due_date.asc())
    )
    return session.exec(stmt).all()


def get_today_activity(session: Session, ctx: str = "default", include_done: bool = False) -> dict[str, list[Note]]:
    """Attività trasversali del giorno: scadute, in scadenza a breve (oggi o
    nei prossimi 2 giorni — stessa soglia "soon" già usata per il badge
    scadenza nelle note), che iniziano oggi, o senza nessuna data —
    indipendentemente da cliente/progetto/stream, per avere un colpo d'occhio
    su cosa affrontare senza girare per il Gantt. Ogni nota finisce in un solo
    bucket anche se soddisfa più criteri (priorità: overdue > due_soon >
    starting_today > no_date)."""
    today = date.today()
    soon_cutoff = today + timedelta(days=2)
    stmt = select(Note).where(
        Note.context == ctx,
        or_(
            and_(Note.due_date.isnot(None), Note.due_date < today),
            and_(Note.due_date.isnot(None), Note.due_date <= soon_cutoff),
            Note.start_date == today,
            and_(Note.start_date.is_(None), Note.due_date.is_(None)),
        ),
    )
    if not include_done:
        stmt = stmt.where(or_(Note.status.is_(None), Note.status != "done"))
    stmt = _exclude_meetings(_exclude_milestone_tag(stmt))
    notes = session.exec(stmt).all()

    overdue, due_soon, starting_today, no_date = [], [], [], []
    for n in notes:
        if n.due_date and n.due_date < today:
            overdue.append(n)
        elif n.due_date and n.due_date <= soon_cutoff:
            due_soon.append(n)
        elif n.start_date == today:
            starting_today.append(n)
        else:
            no_date.append(n)
    overdue.sort(key=lambda n: n.due_date)
    due_soon.sort(key=lambda n: n.due_date)
    starting_today.sort(key=lambda n: n.created_at)
    no_date.sort(key=lambda n: n.created_at)
    return {"overdue": overdue, "due_soon": due_soon, "starting_today": starting_today, "no_date": no_date}


def _fts_query(query: str) -> str:
    import re

    terms = re.findall(r"[\w]+", query, flags=re.UNICODE)
    return " ".join(f"{term}*" for term in terms)


def _search_notes_like(session: Session, query: str, ctx: str = "default", limit: int = 30) -> list[Note]:
    import re

    terms = re.findall(r"[\w]+", query, flags=re.UNICODE)
    if not terms:
        return []

    stmt = select(Note).where(Note.context == ctx)
    for term in terms:
        stmt = stmt.where(
            or_(
                Note.content.ilike(f"%{term}%"),
                Note.tags.ilike(f"%{term}%"),
                Note.project.ilike(f"%{term}%"),
                Note.assignee.ilike(f"%{term}%"),
            )
        )
    stmt = stmt.order_by(Note.created_at.desc()).limit(limit)
    return session.exec(stmt).all()


def search_notes(session: Session, query: str, ctx: str = "default", limit: int = 30) -> list[Note]:
    fts = _fts_query(query)
    if not fts:
        return []

    try:
        rows = session.execute(
            text("""
                SELECT note.id
                FROM note_fts
                JOIN note ON note.id = note_fts.rowid
                WHERE note_fts MATCH :query
                  AND note.context = :ctx
                ORDER BY bm25(note_fts), note.created_at DESC
                LIMIT :limit
            """),
            {"query": fts, "ctx": ctx, "limit": limit},
        ).all()
    except Exception:
        return _add_update_matches(session, _search_notes_like(session, query=query, ctx=ctx, limit=limit),
                                   query, ctx, limit)

    ids = [row[0] for row in rows]
    notes = session.exec(select(Note).where(Note.id.in_(ids))).all() if ids else []
    by_id = {n.id: n for n in notes}
    found = [by_id[nid] for nid in ids if nid in by_id]
    return _add_update_matches(session, found, query, ctx, limit)


def _add_update_matches(session: Session, found: list[Note], query: str, ctx: str, limit: int) -> list[Note]:
    """Aggiunge ai risultati i task il cui testo di UN aggiornamento contiene tutti i termini."""
    import re
    terms = re.findall(r"[\w]+", query, flags=re.UNICODE)
    if not terms:
        return found
    extra = session.exec(
        select(Note).join(NoteUpdate, NoteUpdate.note_id == Note.id)
        .where(Note.context == ctx, *[NoteUpdate.content.ilike(f"%{t}%") for t in terms])
        .order_by(NoteUpdate.created_at.desc()).limit(limit)).all()
    seen = {n.id for n in found}
    return (found + [n for n in extra if n.id not in seen])[:limit]


# ── Recaps ─────────────────────────────────────────────────────────────────────

def save_recap(session: Session, summary: str, notes_count: int,
               recap_date: Optional[date] = None, ctx: str = "default") -> Recap:
    recap = Recap(recap_date=recap_date or date.today(), summary=summary,
                  notes_count=notes_count, context=ctx)
    session.add(recap)
    session.commit()
    session.refresh(recap)
    return recap


def get_recap(session: Session, day: Optional[date] = None, ctx: str = "default") -> Optional[Recap]:
    target = day or date.today()
    stmt = (select(Recap)
            .where(Recap.recap_date == target, Recap.context == ctx)
            .order_by(Recap.created_at.desc()))
    return session.exec(stmt).first()


def delete_recap(session: Session, recap_id: int) -> bool:
    recap = session.get(Recap, recap_id)
    if not recap:
        return False
    session.delete(recap)
    session.commit()
    return True


def get_recent_recaps(session: Session, days: int = 90, ctx: str = "default") -> list[Recap]:
    since = date.today() - timedelta(days=days)
    stmt = (select(Recap)
            .where(Recap.recap_date >= since, Recap.context == ctx)
            .order_by(Recap.recap_date.desc(), Recap.created_at.desc())
            .limit(50))
    return session.exec(stmt).all()


# ── Gantt ──────────────────────────────────────────────────────────────────────

# ── Clients ────────────────────────────────────────────────────────────────────

def get_clients(session: Session, ctx: str = "default") -> list[Client]:
    return session.exec(
        select(Client).where(Client.context == ctx).order_by(Client.created_at.asc())
    ).all()

def add_client(session: Session, name: str, ctx: str = "default") -> Client:
    c = Client(name=name, context=ctx)
    session.add(c); session.commit(); session.refresh(c)
    return c

def edit_client(session: Session, client_id: int, name: Optional[str] = None) -> Optional[Client]:
    c = session.get(Client, client_id)
    if not c: return None
    if name is not None: c.name = name
    session.add(c); session.commit(); session.refresh(c)
    return c

def delete_client(session: Session, client_id: int) -> bool:
    """Elimina il cliente. I progetti collegati restano (client_id -> NULL), non vengono cancellati."""
    c = session.get(Client, client_id)
    if not c: return False
    session.exec(sa_update(GanttProject).where(GanttProject.client_id == client_id).values(client_id=None))
    session.delete(c)
    session.commit()
    return True

def assign_gantt_project_client(session: Session, project_id: int, client_id: Optional[int]) -> Optional[GanttProject]:
    p = session.get(GanttProject, project_id)
    if not p: return None
    p.client_id = client_id
    session.add(p); session.commit(); session.refresh(p)
    return p


# ── Absences ─────────────────────────────────────────────────────────────────

# ── Streams ──────────────────────────────────────────────────────────────────

def get_streams(session: Session, project_id: int) -> list[Stream]:
    return session.exec(
        select(Stream).where(Stream.project_id == project_id).order_by(Stream.created_at.asc())
    ).all()

def add_stream(
    session: Session,
    project_id: int,
    name: str,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> Stream:
    s = Stream(project_id=project_id, name=name, start_date=start_date, end_date=end_date)
    session.add(s); session.commit(); session.refresh(s)
    return s

def edit_stream(
    session: Session,
    stream_id: int,
    name: Optional[str] = None,
    start_date: Optional[date] = None,
    clear_start: bool = False,
    end_date: Optional[date] = None,
    clear_end: bool = False,
) -> Optional[Stream]:
    s = session.get(Stream, stream_id)
    if not s: return None
    if name is not None: s.name = name
    if clear_start:
        s.start_date = None
    elif start_date is not None:
        s.start_date = start_date
    if clear_end:
        s.end_date = None
    elif end_date is not None:
        s.end_date = end_date
    session.add(s); session.commit(); session.refresh(s)
    return s

def delete_stream(session: Session, stream_id: int) -> bool:
    """Elimina lo stream e le sue Fasi. Le note collegate (alle fasi via
    milestone_id, o direttamente allo stream via stream_id) restano, solo
    scollegate."""
    s = session.get(Stream, stream_id)
    if not s: return False
    phase_ids = session.exec(select(Phase.id).where(Phase.stream_id == stream_id)).all()
    if phase_ids:
        session.exec(sa_update(Note).where(Note.milestone_id.in_(phase_ids)).values(milestone_id=None))
        session.exec(sa_delete(Phase).where(Phase.stream_id == stream_id))
    session.exec(sa_update(Note).where(Note.stream_id == stream_id).values(stream_id=None))
    session.delete(s); session.commit()
    return True


# ── Fasi ─────────────────────────────────────────────────────────────────────

STANDARD_PHASE_NAMES = ("Analisi e Requisiti", "Implementazione", "UAT", "Rilascio in PROD")

def get_phases(session: Session, stream_id: int) -> list[Phase]:
    """Ordinate per data inizio (le fasi datate riflettono l'ordine cronologico
    reale del lavoro, non l'ordine in cui sono state create/rinominate); le fasi
    senza data restano in coda, ordinate come prima (sort_order, creazione)."""
    phases = session.exec(select(Phase).where(Phase.stream_id == stream_id)).all()
    phases.sort(key=lambda ph: (ph.start_date is None, ph.start_date or date.max, ph.sort_order, ph.created_at))
    return phases

def add_phase(
    session: Session,
    stream_id: int,
    name: str,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    sort_order: int = 0,
) -> Phase:
    ph = Phase(stream_id=stream_id, name=name, start_date=start_date, end_date=end_date, sort_order=sort_order)
    session.add(ph); session.commit(); session.refresh(ph)
    return ph

def add_standard_phases(session: Session, stream_id: int) -> list[Phase]:
    """Crea in un solo click le fasi tipiche (Analisi e Requisiti / Implementazione /
    UAT / Rilascio in PROD), senza date — l'utente le compila dopo. Non tocca eventuali
    fasi già presenti."""
    return [add_phase(session, stream_id, name, sort_order=i) for i, name in enumerate(STANDARD_PHASE_NAMES)]

def edit_phase(
    session: Session,
    phase_id: int,
    name: Optional[str] = None,
    start_date: Optional[date] = None,
    clear_start: bool = False,
    end_date: Optional[date] = None,
    clear_end: bool = False,
) -> Optional[Phase]:
    ph = session.get(Phase, phase_id)
    if not ph: return None
    if name is not None: ph.name = name
    if clear_start:
        ph.start_date = None
    elif start_date is not None:
        ph.start_date = start_date
    if clear_end:
        ph.end_date = None
    elif end_date is not None:
        ph.end_date = end_date
    if ph.note_id:
        note = session.get(Note, ph.note_id)
        if note:
            if name is not None:
                note.content = name
            if clear_end:
                note.due_date = None
            elif end_date is not None:
                note.due_date = end_date
            note.updated_at = datetime.now(timezone.utc)
            session.add(note)
    session.add(ph); session.commit(); session.refresh(ph)
    return ph

def delete_phase(session: Session, phase_id: int) -> bool:
    """Elimina la fase. La nota auto-creata collegata (note.milestone_id) resta, solo scollegata."""
    ph = session.get(Phase, phase_id)
    if not ph: return False
    session.exec(sa_update(Note).where(Note.milestone_id == phase_id).values(milestone_id=None))
    session.delete(ph); session.commit()
    return True


def get_gantt_projects(session: Session, ctx: str = "default") -> list[GanttProject]:
    return session.exec(
        select(GanttProject)
        .where(GanttProject.context == ctx, GanttProject.archived == False)
        .order_by(GanttProject.created_at.asc())
    ).all()

def get_archived_gantt_projects(session: Session, ctx: str = "default") -> list[GanttProject]:
    return session.exec(
        select(GanttProject)
        .where(GanttProject.context == ctx, GanttProject.archived == True)
        .order_by(GanttProject.created_at.asc())
    ).all()

def archive_gantt_project(session: Session, project_id: int) -> bool:
    p = session.get(GanttProject, project_id)
    if not p:
        return False
    p.archived = True
    session.add(p)
    session.commit()
    return True

def unarchive_gantt_project(session: Session, project_id: int) -> bool:
    p = session.get(GanttProject, project_id)
    if not p:
        return False
    p.archived = False
    session.add(p)
    session.commit()
    return True

def add_gantt_project(
    session: Session,
    name: str,
    color: str = "#818cf8",
    ctx: str = "default",
    is_background: bool = False,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> GanttProject:
    p = GanttProject(name=name, color=color, context=ctx, is_background=is_background,
                      start_date=start_date, end_date=end_date)
    session.add(p); session.commit(); session.refresh(p)
    return p

def edit_gantt_project(
    session: Session,
    project_id: int,
    name: Optional[str] = None,
    color: Optional[str] = None,
    is_background: Optional[bool] = None,
    start_date: Optional[date] = None,
    clear_start: bool = False,
    end_date: Optional[date] = None,
    clear_end: bool = False,
) -> Optional[GanttProject]:
    p = session.get(GanttProject, project_id)
    if not p: return None
    if name is not None: p.name = name
    if color is not None: p.color = color
    if is_background is not None: p.is_background = is_background
    if clear_start:
        p.start_date = None
    elif start_date is not None:
        p.start_date = start_date
    if clear_end:
        p.end_date = None
    elif end_date is not None:
        p.end_date = end_date
    session.add(p); session.commit(); session.refresh(p)
    return p

def delete_gantt_project(session: Session, project_id: int) -> bool:
    """Elimina il progetto e i suoi Stream/Fasi. Note collegate alle fasi restano,
    solo scollegate (milestone_id -> NULL, project -> NULL) — niente viene cancellato oltre a
    progetto, Stream e Fasi."""
    p = session.get(GanttProject, project_id)
    if not p: return False
    # Le note sono la fonte di verità dei progetti (_reconcile_projects_from_notes
    # li ricrea ad ogni lettura del Gantt): senza scollegare anche il nome
    # progetto dalle note, il progetto eliminato "risorge" subito. Il testo e
    # il cliente delle note restano intatti.
    session.exec(
        sa_update(Note)
        .where(Note.context == p.context, func.lower(Note.project) == p.name.lower())
        .values(project=None)
    )
    stream_ids = session.exec(
        select(Stream.id).where(Stream.project_id == project_id)
    ).all()
    if stream_ids:
        phase_ids = session.exec(select(Phase.id).where(Phase.stream_id.in_(stream_ids))).all()
        if phase_ids:
            session.exec(sa_update(Note).where(Note.milestone_id.in_(phase_ids)).values(milestone_id=None))
            session.exec(sa_delete(Phase).where(Phase.stream_id.in_(stream_ids)))
        session.exec(sa_update(Note).where(Note.stream_id.in_(stream_ids)).values(stream_id=None))
        session.exec(sa_delete(Stream).where(Stream.project_id == project_id))
    session.delete(p); session.commit()
    return True

# ── Note Dependencies ──────────────────────────────────────────────────────────

def add_dependency(session: Session, note_id: int, blocker_id: int, ctx: Optional[str] = None) -> Optional[NoteDependency]:
    if note_id == blocker_id:
        return None
    note = session.get(Note, note_id)
    blocker = session.get(Note, blocker_id)
    if not note or not blocker:
        return None
    if note.context != blocker.context:
        return None
    if ctx is not None and (note.context != ctx or blocker.context != ctx):
        return None
    existing = session.exec(
        select(NoteDependency).where(NoteDependency.note_id == note_id, NoteDependency.blocker_id == blocker_id)
    ).first()
    if existing:
        return existing
    dep = NoteDependency(note_id=note_id, blocker_id=blocker_id)
    session.add(dep)
    session.commit()
    session.refresh(dep)
    return dep

def remove_dependency(session: Session, note_id: int, blocker_id: int) -> bool:
    dep = session.exec(
        select(NoteDependency).where(NoteDependency.note_id == note_id, NoteDependency.blocker_id == blocker_id)
    ).first()
    if not dep:
        return False
    session.delete(dep)
    session.commit()
    return True

def get_blockers(session: Session, note_id: int, ctx: Optional[str] = None) -> list[Note]:
    """Note che bloccano note_id."""
    ids = session.exec(select(NoteDependency.blocker_id).where(NoteDependency.note_id == note_id)).all()
    if not ids:
        return []
    stmt = select(Note).where(Note.id.in_(ids))
    if ctx is not None:
        stmt = stmt.where(Note.context == ctx)
    return session.exec(stmt).all()

def get_blocking(session: Session, note_id: int, ctx: Optional[str] = None) -> list[Note]:
    """Note bloccate da note_id."""
    ids = session.exec(select(NoteDependency.note_id).where(NoteDependency.blocker_id == note_id)).all()
    if not ids:
        return []
    stmt = select(Note).where(Note.id.in_(ids))
    if ctx is not None:
        stmt = stmt.where(Note.context == ctx)
    return session.exec(stmt).all()

def get_deps_bulk(session: Session, note_ids: list[int], ctx: Optional[str] = None) -> dict:
    """Ritorna {note_id: {blockers: [...], blocking: [...]}} per una lista di note."""
    if not note_ids:
        return {}
    all_deps = session.exec(
        select(NoteDependency).where(
            or_(NoteDependency.note_id.in_(note_ids), NoteDependency.blocker_id.in_(note_ids))
        )
    ).all()
    result = {nid: {"blockers": [], "blocking": []} for nid in note_ids}
    blocker_ids = set()
    blocking_ids = set()
    for d in all_deps:
        if d.note_id in result:
            result[d.note_id]["blockers"].append(d.blocker_id)
            blocker_ids.add(d.blocker_id)
        if d.blocker_id in result:
            result[d.blocker_id]["blocking"].append(d.note_id)
            blocking_ids.add(d.note_id)
    # Fetch note summaries for tooltip
    all_ref_ids = blocker_ids | blocking_ids
    if all_ref_ids:
        stmt = select(Note).where(Note.id.in_(all_ref_ids))
        if ctx is not None:
            stmt = stmt.where(Note.context == ctx)
        ref_notes = {n.id: n for n in session.exec(stmt).all()}
        for nid, data in result.items():
            data["blocker_notes"] = [
                {"id": rid, "content": ref_notes[rid].content[:60], "status": ref_notes[rid].status}
                for rid in data["blockers"] if rid in ref_notes
            ]
            data["blocking_notes"] = [
                {"id": rid, "content": ref_notes[rid].content[:60], "status": ref_notes[rid].status}
                for rid in data["blocking"] if rid in ref_notes
            ]
    return result


# ── Documents ─────────────────────────────────────────────────────────────────

def add_document(session: Session, note_id: Optional[int], rel_path: str, orig_name: str,
                 mime_type: Optional[str] = None, size_bytes: Optional[int] = None,
                 sha256: Optional[str] = None) -> Document:
    doc = Document(note_id=note_id, rel_path=rel_path, orig_name=orig_name,
                   mime_type=mime_type, size_bytes=size_bytes, sha256=sha256)
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def get_docs_for_note(session: Session, note_id: int) -> list[Document]:
    return session.exec(select(Document).where(Document.note_id == note_id)).all()


def get_docs_bulk(session: Session, note_ids: list[int]) -> dict[int, list]:
    if not note_ids:
        return {}
    docs = session.exec(select(Document).where(Document.note_id.in_(note_ids))).all()
    result: dict[int, list] = {nid: [] for nid in note_ids}
    for d in docs:
        if d.note_id in result:
            result[d.note_id].append(d)
    return result


def delete_document(session: Session, doc_id: int) -> Optional[Document]:
    doc = session.get(Document, doc_id)
    if not doc:
        return None
    session.delete(doc)
    session.commit()
    return doc


def update_doc_analysis(session: Session, doc_id: int, analysis: str) -> Optional[Document]:
    doc = session.get(Document, doc_id)
    if not doc:
        return None
    doc.analysis = analysis
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def get_all_documents(session: Session, ctx: str = "default", limit: int = 200) -> list[Document]:
    """Tutti i documenti del contesto, joinando con note esistenti."""
    stmt = (
        select(Document)
        .join(Note, Document.note_id == Note.id)
        .where(Note.context == ctx)
        .order_by(Document.created_at.desc())
        .limit(limit)
    )
    return session.exec(stmt).all()


# ── Gantt ──────────────────────────────────────────────────────────────────────

def _reconcile_projects_from_notes(session: Session, ctx: str) -> None:
    """Rete di sicurezza: se per qualche motivo una nota con cliente+progetto
    non ha (ancora) fatto scattare _sync_project_client_from_note al momento
    della creazione/modifica, questa riconciliazione (eseguita ad ogni lettura
    del Gantt) recupera i progetti/clienti mancanti — la nota non deve restare
    invisibile nel Gantt solo perché non ha ancora delle date."""
    pairs = session.exec(_exclude_meetings(
        select(Note.cliente, Note.project)
        .where(Note.context == ctx, Note.cliente.isnot(None), Note.project.isnot(None)))
        .distinct()
    ).all()
    for cliente, project in pairs:
        _sync_project_client_from_note(session, project, cliente, ctx)


def get_gantt_data(session: Session, ctx: str = "default") -> dict:
    from db import recurrence
    _reconcile_projects_from_notes(session, ctx=ctx)
    projects = get_gantt_projects(session, ctx=ctx)

    # IDs of notes that are actual blockers of something (appear as blocker_id in NoteDependency)
    blocker_ids_in_use: set[int] = set(
        session.exec(select(NoteDependency.blocker_id)).all()
    )

    clients = get_clients(session, ctx=ctx)
    client_name_map = {c.id: c.name for c in clients}

    # All phase-linked notes for the whole context, grouped by milestone_id
    # (legacy column name, v. Note.milestone_id — ora punta a Phase.id) in Python,
    # per evitare una query per fase (N+1) across every project.
    def _note_period_key(n: Note):
        # Ordine "di periodo": start_date se c'è, altrimenti due_date, altrimenti
        # data di creazione — non l'id/ordine di inserimento della nota.
        return n.start_date or n.due_date or n.created_at.date()

    all_phase_notes = session.exec(
        select(Note).where(Note.context == ctx, Note.milestone_id.isnot(None))
    ).all()
    notes_by_phase: dict[int, list[Note]] = {}
    for n in all_phase_notes:
        notes_by_phase.setdefault(n.milestone_id, []).append(n)
    for notes in notes_by_phase.values():
        notes.sort(key=_note_period_key)

    # Note agganciate direttamente a uno Stream (senza una Fase intermedia) —
    # lavoro semplice dove la nota stessa fa da "fase" nel Gantt.
    direct_stream_notes = session.exec(
        select(Note).where(Note.context == ctx, Note.stream_id.isnot(None))
    ).all()
    notes_by_stream_direct: dict[int, list[Note]] = {}
    for n in direct_stream_notes:
        notes_by_stream_direct.setdefault(n.stream_id, []).append(n)

    def _phase_data(ph: Phase, project_name: str) -> tuple[dict, int, int]:
        linked = notes_by_phase.get(ph.id, [])
        progress_notes = linked[:]
        phase_note = None
        if ph.note_id and not any(n.id == ph.note_id for n in progress_notes):
            phase_note = session.get(Note, ph.note_id)
            if phase_note and phase_note.context == ctx:
                progress_notes.append(phase_note)
        if not ph.note_id:
            phase_note = session.exec(
                select(Note)
                .where(Note.context == ctx, Note.project.ilike(project_name))
                .where(Note.content == ph.name, Note.due_date == ph.end_date)
                .where(or_(
                    Note.tags == "milestone",
                    Note.tags.ilike("milestone,%"),
                    Note.tags.ilike("%,milestone"),
                    Note.tags.ilike("%,milestone,%"),
                ))
            ).first()
            if phase_note and not any(n.id == phase_note.id for n in progress_notes):
                progress_notes.append(phase_note)
        progress_total = len(progress_notes)
        progress_done = sum(1 for n in progress_notes if n.status == "done")
        progress = round(progress_done / progress_total * 100) if progress_total else 0
        return {
            "id": ph.id,
            "name": ph.name,
            "start_date": str(ph.start_date) if ph.start_date else None,
            "end_date": str(ph.end_date) if ph.end_date else None,
            "note_id": ph.note_id,
            "progress": progress,
            "progress_done": progress_done,
            "progress_total": progress_total,
            "linked_notes": [
                {"id": n.id, "content": n.content, "status": n.status,
                 "start_date": str(n.start_date) if n.start_date else None,
                 "due_date": str(n.due_date) if n.due_date else None,
                 "created_at": n.created_at.date().isoformat()}
                for n in linked
            ]
        }, progress_done, progress_total

    def _note_as_phase(n: Note) -> dict:
        """Una nota agganciata direttamente a uno Stream si presenta nel Gantt
        esattamente come una Fase (stessa forma dati) — il suo status ne è
        anche il progress (1 nota, fatta o no), la nota stessa è il contenuto,
        niente sotto-note proprie."""
        return {
            "id": f"note-{n.id}",
            "name": n.content,
            "start_date": str(n.start_date) if n.start_date else None,
            "end_date": str(n.due_date) if n.due_date else None,
            "note_id": n.id,
            "is_note": True,
            "status": n.status,
            "created_at": n.created_at.date().isoformat(),
            "progress": 100 if n.status == "done" else 0,
            "progress_done": 1 if n.status == "done" else 0,
            "progress_total": 1,
            "linked_notes": [],
        }

    def _stream_data(s: Stream, project_name: str) -> tuple[dict, int, int]:
        phases_data = []
        stream_done_total = 0
        stream_notes_total = 0
        for ph in get_phases(session, s.id):
            data, done, total = _phase_data(ph, project_name)
            phases_data.append(data)
            stream_done_total += done
            stream_notes_total += total
        for n in notes_by_stream_direct.get(s.id, []):
            phases_data.append(_note_as_phase(n))
            stream_notes_total += 1
            if n.status == "done":
                stream_done_total += 1
        # Fasi reali e note-come-fase mescolate e riordinate insieme per periodo
        # (senza data in coda), non nell'ordine "prima le Fasi, poi le note".
        phases_data.sort(key=lambda ph: (ph["start_date"] is None, ph["start_date"] or ""))
        progress = round(stream_done_total / stream_notes_total * 100) if stream_notes_total else 0
        # Date effettive dello Stream: se ha almeno una Fase (o nota-come-fase),
        # è il min/max delle loro date a contare, non quelle proprie dello
        # Stream (che restano "di riserva" per quando non ne ha nessuna).
        if phases_data:
            starts = [ph["start_date"] for ph in phases_data if ph["start_date"]]
            ends = [ph["end_date"] for ph in phases_data if ph["end_date"]]
            eff_start = min(starts) if starts else None
            eff_end = max(ends) if ends else None
        else:
            eff_start = str(s.start_date) if s.start_date else None
            eff_end = str(s.end_date) if s.end_date else None
        return {
            "id": s.id,
            "name": s.name,
            "start_date": eff_start,
            "end_date": eff_end,
            "progress": progress,
            "progress_done": stream_done_total,
            "progress_total": stream_notes_total,
            "phases": phases_data,
        }, stream_done_total, stream_notes_total

    # Gantt DERIVATO dai task: ogni progetto mostra semplicemente le sue note
    # (attività) — nessuna struttura Stream/Fase da mantenere a mano. Le
    # tabelle stream/phase restano nel DB (dati storici, nessuna migrazione
    # distruttiva): le note che vi erano agganciate compaiono comunque come
    # attività del progetto.
    # Dipendenze tra task: il frontend ci disegna le frecce blocker → bloccato.
    blocked_by_map: dict[int, list[int]] = {}
    blocks_map: dict[int, list[int]] = {}
    for d in session.exec(select(NoteDependency)).all():
        blocked_by_map.setdefault(d.note_id, []).append(d.blocker_id)
        blocks_map.setdefault(d.blocker_id, []).append(d.note_id)

    result = []
    for p in projects:
        if p.is_background:
            streams_data = []
            notes_with_due = []
            all_proj_notes = []
        else:
            stream_ids = session.exec(select(Stream.id).where(Stream.project_id == p.id)).all()
            phase_ids = (session.exec(select(Phase.id).where(Phase.stream_id.in_(stream_ids))).all()
                         if stream_ids else [])
            linked = [Note.project.ilike(p.name)]
            if stream_ids:
                linked.append(Note.stream_id.in_(stream_ids))
            if phase_ids:
                linked.append(Note.milestone_id.in_(phase_ids))
            stmt = select(Note).where(Note.context == ctx, or_(*linked))
            all_proj_notes = session.exec(_exclude_meetings(_exclude_milestone_tag(stmt))).all()
            notes_with_due = sorted(all_proj_notes, key=_note_period_key)
            streams_data = []

        # Un progetto è a rischio se una sua nota bloccata/in attesa blocca altre note.
        has_risk_blocker = any(
            n.status in ("blocked", "waiting") and n.id in blocker_ids_in_use
            for n in all_proj_notes
        )
        total = len(all_proj_notes)
        done = sum(1 for n in all_proj_notes if n.status == "done")
        project_progress = round(done / total * 100) if total else 0

        result.append({
            "id": p.id,
            "name": p.name,
            "color": p.color,
            "is_background": p.is_background,
            "has_risk_blocker": has_risk_blocker,
            "client_id": p.client_id,
            "client_name": client_name_map.get(p.client_id),
            "start_date": str(p.start_date) if p.start_date else None,
            "end_date": str(p.end_date) if p.end_date else None,
            "streams": streams_data,
            "progress": project_progress,
            "tasks_total": total,
            "tasks_done": done,
            "notes": [
                {"id": n.id, "content": n.content, "due_date": str(n.due_date) if n.due_date else None, "status": n.status,
                 "start_date": str(n.start_date) if n.start_date else None,
                 "assignee": n.assignee, "created_at": n.created_at.date().isoformat(),
                 "blocked_by": blocked_by_map.get(n.id, []),
                 "blocks": blocks_map.get(n.id, []),
                 "recurrence": n.recurrence,
                 "future": ([d.isoformat() for d in recurrence.future_dates(n.recurrence, n.due_date, date.today())]
                            if n.recurrence and n.status != "done" else [])}
                for n in notes_with_due
            ]
        })
    from db import config, team
    return {
        "projects": result,
        "clients": [{"id": c.id, "name": c.name} for c in clients],
        # assenze delle persone del team, con i progetti su cui colorare lo sfondo (None = tutti)
        "absences": team.absences_payload(session, ctx),
        "periods": get_periods(session, ctx),
        "closures": config.get_closures(),
    }


# ── Overview "Oggi" e retrieval per Q&A ───────────────────────────────────────

_OPEN_STATUSES = ("todo", "wip", "waiting", "blocked")
_STOPWORDS = {
    "che", "cosa", "come", "con", "per", "del", "della", "dello", "dei", "delle", "degli", "nel",
    "nella", "nei", "sul", "sulla", "sui", "alla", "alle", "agli", "una", "uno", "gli", "sono",
    "ancora", "abbiamo", "ho", "devo", "ultimo", "ultima", "ultimi", "quali", "quale", "quanto",
    "dove", "quando", "chi", "mio", "mia", "miei", "tra", "fra", "anche", "stato", "stati",
}


def _scope(stmt, cliente: Optional[str] = None, project: Optional[str] = None,
           no_cliente: bool = False, no_project: bool = False):
    """Restringe una query di Note a un cliente e/o progetto (confronto senza maiuscole).
    no_cliente/no_project = "senza cliente / senza progetto"."""
    if no_cliente:
        stmt = stmt.where(Note.cliente.is_(None))
    elif cliente:
        stmt = stmt.where(func.lower(Note.cliente) == cliente.lower())
    if no_project:
        stmt = stmt.where(Note.project.is_(None))
    elif project:
        stmt = stmt.where(func.lower(Note.project) == project.lower())
    return stmt


def get_stale_tasks(session: Session, ctx: str = "default", days: int = 7) -> list[tuple[Note, int]]:
    """Task aperti che nessuno tocca da almeno `days` giorni, dal più fermo, con i giorni di inattività.
    Un task con un sollecito FUTURO non è "fermo": l'hai messo da parte apposta e tornerà da solo in Oggi.
    Serve alla vista di pulizia: mostra soltanto, non cambia nulla."""
    today = date.today()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    notes = session.exec(_exclude_meetings(_exclude_milestone_tag(
        select(Note).where(Note.context == ctx, Note.status.in_(_OPEN_STATUSES))))).all()
    out = []
    for n in notes:
        if n.followup_date and n.followup_date > today:
            continue
        last = (n.updated_at or n.created_at)
        idle = (now - (last.replace(tzinfo=None) if last.tzinfo else last)).days
        if idle >= days:
            out.append((n, idle))
    return sorted(out, key=lambda t: -t[1])


def touch_note(session: Session, note_id: int, ctx: str) -> Optional[Note]:
    """"Ancora attivo": segna il task come rivisto oggi senza modificarne il contenuto."""
    note = get_note_for_ctx(session, note_id, ctx=ctx)
    if not note:
        return None
    note.updated_at = datetime.now(timezone.utc)
    session.add(note)
    session.commit()
    session.refresh(note)
    return note


def get_overview(session: Session, ctx: str = "default", stale_days: int = 7) -> dict:
    """Colpo d'occhio per la schermata Oggi, calcolato dagli stessi task/note
    (nessuna struttura parallela): in corso, in attesa/bloccati, fermi da
    `stale_days` giorni, conteggio inbox (note non classificate recenti) e
    note più recenti."""
    from db import config, team
    open_stmt = _exclude_milestone_tag(
        select(Note).where(Note.context == ctx, Note.status.in_(_OPEN_STATUSES))
    )
    open_notes = session.exec(open_stmt).all()
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=stale_days)

    def _naive(dt: datetime) -> datetime:
        return dt.replace(tzinfo=None) if dt.tzinfo else dt

    today = date.today()
    followups = sorted((n for n in open_notes if n.followup_date and n.followup_date <= today),
                       key=lambda n: n.followup_date)
    wip = [n for n in open_notes if n.status == "wip"]
    waiting = [n for n in open_notes if n.status in ("waiting", "blocked")]
    stale = [n for n, _ in get_stale_tasks(session, ctx, stale_days)]      # stessa regola della vista di pulizia
    projects: dict[str, int] = {}
    for n in open_notes:
        if n.project:
            projects[n.project] = projects.get(n.project, 0) + 1

    inbox = get_inbox_notes(session, days=7, ctx=ctx, limit=200)
    recent = session.exec(
        _exclude_meetings(_exclude_milestone_tag(select(Note).where(Note.context == ctx)))
        .order_by(Note.created_at.desc()).limit(5)
    ).all()
    return {
        "followups": followups, "wip": wip, "waiting": waiting, "stale": stale[:10], "stale_count": len(stale), "recent": recent,
        "inbox_count": len(inbox), "open_count": len(open_notes),
        "absent": team.absent_overview(session, ctx),
        "projects": sorted(projects.items(), key=lambda kv: -kv[1])[:8],
    }


def search_notes_any(session: Session, query: str, ctx: str = "default", limit: int = 12,
                     cliente: Optional[str] = None, project: Optional[str] = None) -> list[Note]:
    """Retrieval per domande in linguaggio naturale: i termini significativi
    sono in OR (la ricerca normale li vuole tutti in AND, quindi una domanda
    intera non troverebbe nulla). FTS5 con ranking bm25; ripiego su LIKE."""
    import re

    terms = [t for t in re.findall(r"[\w]+", query.lower(), flags=re.UNICODE)
             if len(t) >= 3 and t not in _STOPWORDS]
    if not terms:
        return []
    found = _search_any_in_notes(session, terms, ctx, limit, cliente, project)
    # anche i task in cui a corrispondere è un loro aggiornamento ("in attesa esecuzione AMS")
    by_update = session.exec(_scope(
        select(Note).join(NoteUpdate, NoteUpdate.note_id == Note.id).where(
            Note.context == ctx, or_(*[NoteUpdate.content.ilike(f"%{t}%") for t in terms])),
        cliente, project).order_by(NoteUpdate.created_at.desc()).limit(limit)).all()
    seen = {n.id for n in found}
    return (found + [n for n in by_update if n.id not in seen])[:limit]


def _search_any_in_notes(session: Session, terms: list[str], ctx: str, limit: int,
                         cliente: Optional[str], project: Optional[str]) -> list[Note]:
    try:
        rows = session.execute(
            text("""
                SELECT note.id
                FROM note_fts
                JOIN note ON note.id = note_fts.rowid
                WHERE note_fts MATCH :query AND note.context = :ctx
                  AND (:cliente IS NULL OR lower(note.cliente) = lower(:cliente))
                  AND (:project IS NULL OR lower(note.project) = lower(:project))
                ORDER BY bm25(note_fts), note.created_at DESC
                LIMIT :limit
            """),
            {"query": " OR ".join(f"{t}*" for t in terms), "ctx": ctx, "limit": limit,
             "cliente": cliente or None, "project": project or None},
        ).all()
        ids = [r[0] for r in rows]
        if ids:
            by_id = {n.id: n for n in session.exec(select(Note).where(Note.id.in_(ids))).all()}
            return [by_id[i] for i in ids if i in by_id]
        return []
    except Exception:
        stmt = _scope(select(Note).where(
            Note.context == ctx,
            or_(*[Note.content.ilike(f"%{t}%") for t in terms]),
        ), cliente, project).order_by(Note.created_at.desc()).limit(limit)
        return session.exec(stmt).all()


def get_notes_between(session: Session, start: date, end: date, ctx: str = "default", limit: int = 20,
                      cliente: Optional[str] = None, project: Optional[str] = None) -> list[Note]:
    lo = datetime.combine(start, datetime.min.time()).replace(tzinfo=timezone.utc)
    hi = datetime.combine(end, datetime.max.time()).replace(tzinfo=timezone.utc)
    stmt = (
        _scope(_exclude_milestone_tag(select(Note).where(Note.context == ctx)), cliente, project)
        .where(Note.created_at >= lo, Note.created_at <= hi)
        .order_by(Note.created_at.desc()).limit(limit)
    )
    return session.exec(stmt).all()


# ── Link ───────────────────────────────────────────────────────────────────────

_URL_RE = None


def extract_urls(text_: str) -> list[str]:
    """URL http(s) presenti nel testo, senza punteggiatura finale, senza doppioni."""
    import re
    global _URL_RE
    if _URL_RE is None:
        _URL_RE = re.compile(r"https?://[^\s<>\"'\])]+", re.IGNORECASE)
    seen, out = set(), []
    for m in _URL_RE.findall(text_ or ""):
        url = m.rstrip(".,;:!?)")
        if url and url not in seen:
            seen.add(url)
            out.append(url)
    return out


def link_source(url: str) -> str:
    """Etichetta breve della provenienza (OneDrive, Google Drive, SharePoint, dominio)."""
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    if host.endswith("sharepoint.com"):
        return "SharePoint"
    if host in ("1drv.ms", "onedrive.live.com") or host.endswith("onedrive.com"):
        return "OneDrive"
    if host in ("drive.google.com", "docs.google.com", "sheets.google.com", "slides.google.com"):
        return "Google Drive"
    return host.removeprefix("www.") or "web"


def _title_from_note(content: str, url: str) -> str:
    """Nome proposto: il testo della nota senza URL (prima riga utile), altrimenti la provenienza."""
    stripped = content
    for u in extract_urls(content):
        stripped = stripped.replace(u, " ")
    for line in stripped.splitlines():
        line = " ".join(line.split()).strip(" -:·")
        if line:
            return line[:80]
    return link_source(url)


def add_link(session: Session, url: str, title: str = "", cliente: Optional[str] = None,
             project: Optional[str] = None, note_id: Optional[int] = None, ctx: str = "default") -> Link:
    link = Link(url=url.strip(), title=(title or "").strip().upper(), cliente=cliente or None,
                project=project or None, note_id=note_id, context=ctx)
    if not link.title:
        link.title = link_source(link.url).upper()
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def sync_links_from_note(session: Session, note: Note) -> int:
    """Salva come Link gli URL contenuti nella nota. Idempotente: un URL già
    presente nel contesto non viene duplicato (se manca cliente/progetto, lo
    eredita dalla nota — senza mai sovrascrivere ciò che l'utente ha impostato)."""
    created = 0
    for url in extract_urls(note.content):
        existing = session.exec(
            select(Link).where(Link.context == note.context, Link.url == url)
        ).first()
        if existing:
            changed = False
            if not existing.cliente and note.cliente:
                existing.cliente, changed = note.cliente, True
            if not existing.project and note.project:
                existing.project, changed = note.project, True
            if changed:
                session.add(existing)
                session.commit()
            continue
        add_link(session, url, title=_title_from_note(note.content, url),
                 cliente=note.cliente, project=note.project, note_id=note.id, ctx=note.context)
        created += 1
    return created


def get_links(session: Session, ctx: str = "default", query: str = "",
              cliente: Optional[str] = None, project: Optional[str] = None,
              sort: str = "recent") -> list[Link]:
    stmt = select(Link).where(Link.context == ctx)
    if cliente:
        stmt = stmt.where(Link.cliente.ilike(cliente))
    if project:
        stmt = stmt.where(Link.project.ilike(project))
    for term in query.split():
        like = f"%{term}%"
        stmt = stmt.where(or_(Link.title.ilike(like), Link.url.ilike(like),
                              Link.cliente.ilike(like), Link.project.ilike(like)))
    if sort == "title":
        stmt = stmt.order_by(func.lower(Link.title).asc())
    elif sort == "cliente":
        stmt = stmt.order_by(Link.cliente.is_(None), func.lower(Link.cliente).asc(),
                             func.lower(Link.project).asc(), func.lower(Link.title).asc())
    else:
        stmt = stmt.order_by(Link.created_at.desc())
    return session.exec(stmt).all()


def get_links_bulk(session: Session, note_ids: list[int]) -> dict[int, list[Link]]:
    """Link collegati a ciascuna nota (Link.note_id), per mostrarli sulle schede."""
    result: dict[int, list[Link]] = {nid: [] for nid in note_ids}
    if note_ids:
        for l in session.exec(select(Link).where(Link.note_id.in_(note_ids)).order_by(Link.id)).all():
            result[l.note_id].append(l)
    return result


def get_link_for_ctx(session: Session, link_id: int, ctx: str) -> Optional[Link]:
    link = session.get(Link, link_id)
    return link if link and link.context == ctx else None


def edit_link(session: Session, link_id: int, ctx: str, url: Optional[str] = None,
              title: Optional[str] = None, cliente: Optional[str] = None,
              project: Optional[str] = None, set_note: bool = False,
              note_id: Optional[int] = None) -> Optional[Link]:
    """set_note=True applica note_id (anche None = scollega dalla nota)."""
    link = get_link_for_ctx(session, link_id, ctx)
    if not link:
        return None
    if set_note:
        if note_id is not None and not get_note_for_ctx(session, note_id, ctx):
            return None
        link.note_id = note_id
    if url is not None:
        link.url = url.strip()
    if title is not None:
        link.title = title.strip().upper() or link_source(link.url).upper()
    if cliente is not None:
        link.cliente = cliente.strip() or None
    if project is not None:
        link.project = project.strip() or None
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def delete_link(session: Session, link_id: int, ctx: str) -> bool:
    link = get_link_for_ctx(session, link_id, ctx)
    if not link:
        return False
    session.delete(link)
    session.commit()
    return True


URGENCY_LABELS = ["🔔 Da sollecitare", "🔴 Scaduti", "🟠 In scadenza (7 giorni)", "🟡 Priorità alta",
                  "🔵 In corso", "⚪ Altri aperti"]


def urgency_band(n: Note, today: Optional[date] = None) -> int:
    """0 da sollecitare · 1 scaduto · 2 scade entro 7 giorni · 3 priorità alta · 4 in corso · 5 altro."""
    today = today or date.today()
    if n.followup_date and n.followup_date <= today:
        return 0
    if n.due_date and n.due_date < today:
        return 1
    if n.due_date and n.due_date <= today + timedelta(days=7):
        return 2
    if n.priority == "high":
        return 3
    if n.status == "wip":
        return 4
    return 5


def get_priority_tasks(session: Session, ctx: str = "default", limit: int = 12,
                       cliente: Optional[str] = None, project: Optional[str] = None) -> list[Note]:
    """Task aperti in ordine di urgenza (v. urgency_band), poi per scadenza e priorità.
    Serve alle domande su "cosa devo fare / priorità / scadenze"."""
    today = date.today()
    notes = session.exec(_scope(
        _exclude_milestone_tag(
            select(Note).where(Note.context == ctx, Note.status.in_(_OPEN_STATUSES))
        ), cliente, project)
    ).all()
    prio = {"high": 0, "medium": 1, "low": 2}
    return sorted(notes, key=lambda n: (urgency_band(n, today), n.due_date or date.max,
                                        prio.get(n.priority, 1), n.created_at.replace(tzinfo=None)))[:limit]


# ── Pagina cliente/progetto ────────────────────────────────────────────────────

def get_hub_index(session: Session, ctx: str = "default") -> list[dict]:
    """Elenco clienti → progetti con i conteggi, calcolato dalle note (la fonte di
    verità di cliente/progetto) più i clienti/progetti Gantt ancora senza note."""
    today = date.today()
    notes = session.exec(_exclude_milestone_tag(select(Note).where(Note.context == ctx))).all()
    clients: dict[str, dict] = {}   # chiave minuscola → {"name", "projects": {chiave: {...}}}

    def slot(cliente: Optional[str], project: Optional[str]) -> dict:
        ck = (cliente or "").lower()
        c = clients.setdefault(ck, {"name": cliente, "projects": {}})
        pk = (project or "").lower()
        return c["projects"].setdefault(pk, {"project": project, "open": 0, "overdue": 0,
                                              "followups": 0, "done": 0, "last": ""})

    for n in notes:
        is_meeting = "meeting" in n.tags_list()
        if not n.cliente and not n.project and not is_meeting:
            continue                     # un meeting senza cliente/progetto va comunque raggiungibile ("Senza cliente")
        p = slot(n.cliente, n.project)
        stamp = (n.updated_at or n.created_at).isoformat()
        p["last"] = max(p["last"], stamp)
        if n.status == "done":
            p["done"] += 1
        elif n.status in _OPEN_STATUSES:
            p["open"] += 1
            if n.due_date and n.due_date < today:
                p["overdue"] += 1
            if n.followup_date and n.followup_date <= today:
                p["followups"] += 1

    # clienti/progetti presenti nel Gantt ma ancora senza note
    names = {c.id: c.name for c in session.exec(select(Client).where(Client.context == ctx)).all()}
    for name in names.values():
        clients.setdefault(name.lower(), {"name": name, "projects": {}})
    for gp in session.exec(select(GanttProject).where(
            GanttProject.context == ctx, GanttProject.is_background == False,  # noqa: E712
            GanttProject.archived == False)).all():  # noqa: E712
        slot(names.get(gp.client_id), gp.name)

    out = []
    for c in clients.values():
        projects = sorted(c["projects"].values(),
                          key=lambda p: (-p["open"], (p["project"] or "~").lower()))
        out.append({
            "cliente": c["name"],
            "open": sum(p["open"] for p in projects),
            "overdue": sum(p["overdue"] for p in projects),
            "followups": sum(p["followups"] for p in projects),
            "projects": projects,
        })
    # clienti con lavoro aperto in alto; "senza cliente" sempre in fondo
    out.sort(key=lambda c: (c["cliente"] is None, -c["open"], (c["cliente"] or "").lower()))
    return out


def get_hub_detail(session: Session, ctx: str = "default", cliente: Optional[str] = None,
                   project: Optional[str] = None, no_cliente: bool = False,
                   no_project: bool = False) -> dict:
    """Tutto ciò che riguarda un cliente e/o progetto in un colpo solo."""
    today = date.today()
    notes = session.exec(_scope(
        _exclude_milestone_tag(select(Note).where(Note.context == ctx)),
        cliente, project, no_cliente, no_project)).all()
    prio = {"high": 0, "medium": 1, "low": 2}
    meetings = sorted((n for n in notes if "meeting" in n.tags_list()),
                      key=lambda n: n.created_at.replace(tzinfo=None), reverse=True)
    notes = [n for n in notes if "meeting" not in n.tags_list()]       # i verbali hanno la loro sezione
    open_ = sorted((n for n in notes if n.status in _OPEN_STATUSES),
                   key=lambda n: (urgency_band(n, today), n.due_date or date.max, prio.get(n.priority, 1)))
    done = sorted((n for n in notes if n.status == "done"),
                  key=lambda n: (n.updated_at or n.created_at).replace(tzinfo=None), reverse=True)
    plain = sorted((n for n in notes if n.status is None),
                   key=lambda n: n.created_at.replace(tzinfo=None), reverse=True)
    links = get_links(session, ctx=ctx, cliente=None if no_cliente else cliente,
                      project=None if no_project else project)
    if no_cliente:
        links = [l for l in links if not l.cliente]
    if no_project:
        links = [l for l in links if not l.project]
    docs_map = get_docs_bulk(session, [n.id for n in notes])
    upcoming = [n.due_date for n in open_ if n.due_date and n.due_date >= today]
    return {
        "open": open_, "done": done[:10], "plain": plain[:10], "meetings": meetings[:50], "links": links,
        "docs_map": docs_map,
        "stats": {
            "open": len(open_), "done": len(done),
            "overdue": sum(1 for n in open_ if n.due_date and n.due_date < today),
            "waiting": sum(1 for n in open_ if n.status in ("waiting", "blocked")),
            "followups": sum(1 for n in open_ if n.followup_date and n.followup_date <= today),
            "next_due": min(upcoming).isoformat() if upcoming else None,
        },
        "bands": [urgency_band(n, today) for n in open_],
    }


# ── Aggiornamenti datati sui task ──────────────────────────────────────────────

def refresh_update_cache(session: Session, note: Note) -> None:
    """Riallinea update_count / last_update sulla nota (v. Note). Non fa commit."""
    ups = session.exec(select(NoteUpdate).where(NoteUpdate.note_id == note.id)
                       .order_by(NoteUpdate.created_at.desc(), NoteUpdate.id.desc())).all()
    note.update_count = len(ups)
    note.last_update = ups[0].content if ups else None
    note.last_update_at = ups[0].created_at if ups else None
    session.add(note)


def get_updates(session: Session, note_id: int) -> list[NoteUpdate]:
    """Dal più recente al più vecchio."""
    return session.exec(select(NoteUpdate).where(NoteUpdate.note_id == note_id)
                        .order_by(NoteUpdate.created_at.desc(), NoteUpdate.id.desc())).all()


def get_updates_bulk(session: Session, note_ids: list[int], per_note: int = 5) -> dict[int, list[NoteUpdate]]:
    if not note_ids:
        return {}
    rows = session.exec(select(NoteUpdate).where(NoteUpdate.note_id.in_(note_ids))
                        .order_by(NoteUpdate.created_at.desc(), NoteUpdate.id.desc())).all()
    out: dict[int, list[NoteUpdate]] = {}
    for u in rows:
        if len(out.setdefault(u.note_id, [])) < per_note:
            out[u.note_id].append(u)
    return out


def add_update(session: Session, note: Note, content: str) -> NoteUpdate:
    upd = NoteUpdate(note_id=note.id, content=content.strip())
    session.add(upd)
    session.flush()
    refresh_update_cache(session, note)
    note.updated_at = datetime.now(timezone.utc)
    session.commit()
    session.refresh(upd)
    session.refresh(note)
    return upd


def get_update_for_ctx(session: Session, update_id: int, ctx: str) -> tuple[Optional[NoteUpdate], Optional[Note]]:
    upd = session.get(NoteUpdate, update_id)
    note = session.get(Note, upd.note_id) if upd else None
    if not upd or not note or note.context != ctx:
        return None, None
    return upd, note


def edit_update(session: Session, update_id: int, ctx: str, content: str) -> Optional[Note]:
    upd, note = get_update_for_ctx(session, update_id, ctx)
    if not upd:
        return None
    upd.content = content.strip()
    session.add(upd)
    session.flush()
    refresh_update_cache(session, note)
    session.commit()
    session.refresh(note)
    return note


def delete_update(session: Session, update_id: int, ctx: str) -> Optional[Note]:
    upd, note = get_update_for_ctx(session, update_id, ctx)
    if not upd:
        return None
    session.delete(upd)
    session.flush()
    refresh_update_cache(session, note)
    session.commit()
    session.refresh(note)
    return note


# ── Registro delle decisioni (dai meeting) ─────────────────────────────────────

def get_decisions(session: Session, ctx: str = "default", cliente: Optional[str] = None,
                  project: Optional[str] = None, no_cliente: bool = False, no_project: bool = False,
                  since: Optional[datetime] = None, limit: int = 50) -> list[dict]:
    """Le decisioni annotate nei meeting, dalla più recente. Sono dati letti dal contenuto
    strutturato delle note taggate "meeting": nessuna tabella separata da mantenere."""
    from web.services.meeting import MEETING_TAG, parse_meeting
    stmt = _scope(select(Note).where(Note.context == ctx, Note.tags.ilike(f"%{MEETING_TAG}%")),
                  cliente, project, no_cliente, no_project).order_by(Note.created_at.desc())
    out: list[dict] = []
    for n in session.exec(stmt).all():
        if MEETING_TAG not in n.tags_list():
            continue
        if since and n.created_at.replace(tzinfo=None) < since:
            continue
        parsed = parse_meeting(n.content)
        for d in parsed["decisions"]:
            out.append({"text": d, "note_id": n.id, "meeting": parsed["title"],
                        "date": n.created_at.date().isoformat(), "cliente": n.cliente, "project": n.project})
            if len(out) >= limit:
                return out
    return out
