from datetime import datetime, date, timezone
from typing import Optional
from sqlmodel import SQLModel, Field, JSON, Column
import json


PRIORITIES = ("low", "medium", "high")
STATUSES = ("todo", "wip", "waiting", "blocked", "done")
# Stati rimossi (nessun task li usava): un dato che li contenga — es. un vecchio backup — vale "todo"
LEGACY_STATUSES = {"backlog": "todo", "discuss": "todo"}

class Context(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Note(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    content: str
    tags: str = Field(default="")
    cliente: Optional[str] = Field(default=None, index=True)
    project: Optional[str] = None
    priority: str = Field(default="medium")
    start_date: Optional[date] = None
    due_date: Optional[date] = None
    # Per i task in attesa: quando "sollecitare" (risale in Oggi da quel giorno)
    followup_date: Optional[date] = None
    # Ricorrenza (regola compatta, v. db/recurrence.py): completando il task ne nasce il successivo
    recurrence: Optional[str] = None
    # Quando il task è stato completato (impostato al passaggio a "done", azzerato se riaperto):
    # serve ai report "cosa ho completato nel periodo" senza dipendere da updated_at
    completed_at: Optional[datetime] = None
    # Riepilogo degli aggiornamenti (v. NoteUpdate), tenuto allineato da crud: evita un join
    # ad ogni lista di note (Oggi, Board, Clienti, ricerca…)
    update_count: int = Field(default=0)
    last_update: Optional[str] = None
    last_update_at: Optional[datetime] = None
    status: Optional[str] = Field(default=None, index=True)
    assignee: Optional[str] = None
    context: str = Field(default="default", index=True)
    sort_order: int = Field(default=0)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    # Nome legacy: la colonna si chiamava "milestone_id" quando puntava allo Stream
    # (poi rinominato da Milestone); ora punta alla Fase (Phase) dentro lo Stream —
    # mantiene il nome fisico originale per evitare di toccare la tabella note via
    # Alembic batch mode, che ricrea la tabella e con essa i trigger FTS5.
    milestone_id: Optional[int] = Field(default=None, foreign_key="phase.id")
    # Aggancio diretto a uno Stream, senza passare da una Fase — per lavoro
    # semplice che non merita una scomposizione in fasi (es. "attività extra"):
    # la nota stessa fa da "fase" nel Gantt, con le sue date. Mutuamente
    # esclusivo con milestone_id (impostare l'uno azzera l'altro, v. edit_note).
    stream_id: Optional[int] = Field(default=None, foreign_key="stream.id")
    # Bozza email generata dall'AI a partire da questa nota — salvata così un
    # secondo clic sul pulsante ✉️ mostra la bozza esistente invece di
    # richiamare l'AI da capo (che resta usata solo per generarla la prima
    # volta o per applicare una richiesta di modifica).
    email_subject: Optional[str] = None
    email_body: Optional[str] = None

    def tags_list(self) -> list[str]:
        return [t.strip() for t in self.tags.split(",") if t.strip()]


class Recap(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    recap_date: date = Field(default_factory=date.today)
    summary: str
    notes_count: int = 0
    context: str = Field(default="default")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Client(SQLModel, table=True):
    """Cliente di consulenza — raggruppa uno o più GanttProject."""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    context: str = Field(default="default", index=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Person(SQLModel, table=True):
    """Persona del team (tu compreso). `all_projects`: lavora su TUTTI i progetti, anche futuri
    (tipicamente chi gestisce); gli altri sono assegnati a singoli progetti (v. PersonProject)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    color: Optional[str] = None
    all_projects: bool = Field(default=False)
    context: str = Field(default="default", index=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PersonProject(SQLModel, table=True):
    """Assegnazione di una persona a un progetto del Gantt."""
    id: Optional[int] = Field(default=None, primary_key=True)
    person_id: int = Field(foreign_key="person.id", index=True)
    project_id: int = Field(foreign_key="ganttproject.id", index=True)


class Absence(SQLModel, table=True):
    """Assenza (ferie, malattia, trasferta…) di una persona del team. Colora lo sfondo del Gantt
    solo sui progetti a cui la persona lavora. `person` (testo) e `color` sono colonne storiche,
    mantenute per compatibilità: ora contano `person_id` (→ Person) e `description`."""
    id: Optional[int] = Field(default=None, primary_key=True)
    person: str
    person_id: Optional[int] = Field(default=None, foreign_key="person.id", index=True)
    description: Optional[str] = None
    start_date: date
    end_date: date
    color: Optional[str] = None
    context: str = Field(default="default", index=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GanttProject(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    color: str = Field(default="#818cf8")
    context: str = Field(default="default")
    is_background: bool = Field(default=False)
    archived: bool = Field(default=False)
    client_id: Optional[int] = Field(default=None, foreign_key="client.id", index=True)
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Stream(SQLModel, table=True):
    """Uno "Stream" di lavoro dentro un GanttProject, diretto figlio del progetto.
    Raggruppa N Fasi (Phase), ciascuna con le proprie date. Ha anche proprie
    start_date/end_date, ma sono "di riserva": se lo Stream ha almeno una Fase,
    nel Gantt vince l'aggregato (min/max tra le date delle Fasi, v.
    crud._stream_data) — le date qui salvate contano solo per uno Stream senza
    Fasi, per poterlo comunque piazzare sulla timeline senza doverne creare una."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="ganttproject.id")
    name: str
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Phase(SQLModel, table=True):
    """Una fase di lavoro dentro uno Stream (es. Analisi e Requisiti, Implementazione,
    UAT): nome + date opzionali (appare come barra sulla timeline solo se entrambe le
    date sono valorizzate). Raggruppa N Note (Note.milestone_id) e ne calcola il
    progress — è l'unico livello a cui le note si agganciano per avere una collocazione
    temporale nel Gantt."""
    id: Optional[int] = Field(default=None, primary_key=True)
    stream_id: int = Field(foreign_key="stream.id")
    name: str
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    note_id: Optional[int] = Field(default=None, foreign_key="note.id")
    sort_order: int = Field(default=0)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class NoteDependency(SQLModel, table=True):
    """note_id dipende da (è bloccata da) blocker_id."""
    id: Optional[int] = Field(default=None, primary_key=True)
    note_id: int = Field(foreign_key="note.id")
    blocker_id: int = Field(foreign_key="note.id")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Document(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    note_id: Optional[int] = Field(default=None, foreign_key="note.id")
    rel_path: str                      # relativo a doc_root configurato
    orig_name: str
    mime_type: Optional[str] = None
    size_bytes: Optional[int] = None
    sha256: Optional[str] = None
    analysis: Optional[str] = None    # summary AI salvato dopo analisi
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Link(SQLModel, table=True):
    """Link salvato (OneDrive, Google Drive, SharePoint, pagine web...) con
    cliente/progetto opzionali. Nasce a mano oppure in automatico dagli URL
    incollati nelle note (note_id = nota di origine)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    url: str
    title: str = Field(default="")
    cliente: Optional[str] = Field(default=None, index=True)
    project: Optional[str] = None
    note_id: Optional[int] = Field(default=None, foreign_key="note.id")
    context: str = Field(default="default", index=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)


class NoteUpdate(SQLModel, table=True):
    """Aggiornamento datato su un task/nota (es. "in attesa esecuzione AMS"): il diario
    di avanzamento, separato dal testo originale che non viene mai riscritto."""
    id: Optional[int] = Field(default=None, primary_key=True)
    note_id: int = Field(foreign_key="note.id", index=True)
    content: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)
