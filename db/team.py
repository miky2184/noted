"""Team: persone, assegnazione ai progetti, assenze e relativi controlli.

Una persona può lavorare su TUTTI i progetti (`all_projects`, di norma chi gestisce) oppure su singoli
progetti assegnati. Le assenze colorano il Gantt solo sui progetti della persona, e servono per
avvisare quando un task viene assegnato a chi è assente nel giorno della scadenza.
"""
import re
from datetime import date, timedelta
from typing import Optional

from sqlmodel import Session, select

from db.models import Absence, GanttProject, Person, PersonProject

# Tinte tenui, volutamente poche: lo sfondo del Gantt non deve diventare un arlecchino.
PALETTE = ["#8b93d6", "#5fa8a0", "#c9a25f", "#c47a8a", "#8a7fc4", "#7da66a", "#6f9fc4"]
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def split_legacy_person(text: str) -> tuple[str, Optional[str]]:
    """Il vecchio campo assenza.person conteneva nome e descrizione ("michele.micunco - zurigo")."""
    name, _, desc = (text or "").partition(" - ")
    return (name.strip() or (text or "").strip() or "?"), (desc.strip() or None)


def _valid_color(color: Optional[str]) -> Optional[str]:
    if color is None or color == "":
        return None
    if not _HEX.match(color):
        raise ValueError("Colore non valido (usa il formato #rrggbb)")
    return color


def _name_taken(session: Session, ctx: str, name: str, ignore_id: Optional[int] = None) -> bool:
    for p in session.exec(select(Person).where(Person.context == ctx)).all():
        if p.id != ignore_id and p.name.lower() == name.lower():
            return True
    return False


def _next_color(session: Session, ctx: str) -> str:
    used = [p.color for p in session.exec(select(Person).where(Person.context == ctx)).all()]
    for c in PALETTE:
        if c not in used:
            return c
    return PALETTE[len(used) % len(PALETTE)]


# ── persone ────────────────────────────────────────────────────────────────────

def get_people(session: Session, ctx: str) -> list[Person]:
    return session.exec(select(Person).where(Person.context == ctx).order_by(Person.id)).all()


def get_person(session: Session, person_id: int, ctx: str) -> Optional[Person]:
    p = session.get(Person, person_id)
    return p if p and p.context == ctx else None


def add_person(session: Session, ctx: str, name: str, color: Optional[str] = None,
               all_projects: bool = False) -> Person:
    name = (name or "").strip()
    if not name:
        raise ValueError("Nome obbligatorio")
    if _name_taken(session, ctx, name):
        raise ValueError("Esiste già una persona con questo nome")
    p = Person(name=name, color=_valid_color(color) or _next_color(session, ctx),
               all_projects=all_projects, context=ctx)
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def edit_person(session: Session, person_id: int, ctx: str, name: Optional[str] = None,
                color: Optional[str] = None, all_projects: Optional[bool] = None) -> Optional[Person]:
    p = get_person(session, person_id, ctx)
    if not p:
        return None
    if name is not None:
        name = name.strip()
        if not name:
            raise ValueError("Nome obbligatorio")
        if _name_taken(session, ctx, name, ignore_id=person_id):
            raise ValueError("Esiste già una persona con questo nome")
        p.name = name
    if color is not None:
        p.color = _valid_color(color) or _next_color(session, ctx)
    if all_projects is not None:
        p.all_projects = all_projects
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def delete_person(session: Session, person_id: int, ctx: str) -> bool:
    """Elimina la persona, le sue assegnazioni e le sue assenze."""
    p = get_person(session, person_id, ctx)
    if not p:
        return False
    for a in session.exec(select(Absence).where(Absence.person_id == person_id)).all():
        session.delete(a)
    for pp in session.exec(select(PersonProject).where(PersonProject.person_id == person_id)).all():
        session.delete(pp)
    session.delete(p)
    session.commit()
    return True


def get_person_project_ids(session: Session, person_id: int) -> list[int]:
    return sorted(pp.project_id for pp in session.exec(
        select(PersonProject).where(PersonProject.person_id == person_id)).all())


def set_person_projects(session: Session, person_id: int, ctx: str, project_ids: list[int]) -> Optional[list[int]]:
    """Sostituisce i progetti della persona. I progetti devono esistere in questo contesto."""
    p = get_person(session, person_id, ctx)
    if not p:
        return None
    valid = {gp.id for gp in session.exec(select(GanttProject).where(GanttProject.context == ctx)).all()}
    wanted = sorted(set(project_ids))
    unknown = [i for i in wanted if i not in valid]
    if unknown:
        raise ValueError(f"Progetto non trovato: {unknown[0]}")
    for pp in session.exec(select(PersonProject).where(PersonProject.person_id == person_id)).all():
        session.delete(pp)
    session.flush()
    for pid in wanted:
        session.add(PersonProject(person_id=person_id, project_id=pid))
    session.commit()
    return wanted


# ── assenze ────────────────────────────────────────────────────────────────────

def get_absences(session: Session, ctx: str) -> list[Absence]:
    return session.exec(select(Absence).where(Absence.context == ctx, Absence.person_id.isnot(None))
                        .order_by(Absence.start_date, Absence.id)).all()


def get_absence(session: Session, absence_id: int, ctx: str) -> Optional[Absence]:
    a = session.get(Absence, absence_id)
    return a if a and a.context == ctx else None


def add_absence(session: Session, ctx: str, person_id: int, start: date, end: date,
                description: Optional[str] = None) -> Optional[Absence]:
    p = get_person(session, person_id, ctx)
    if not p:
        return None
    if end < start:
        raise ValueError("La data di fine non può precedere quella di inizio")
    a = Absence(person=p.name, person_id=p.id, description=(description or "").strip() or None,
                start_date=start, end_date=end, context=ctx)
    session.add(a)
    session.commit()
    session.refresh(a)
    return a


def edit_absence(session: Session, absence_id: int, ctx: str, start: Optional[date] = None,
                 end: Optional[date] = None, description: Optional[str] = None) -> Optional[Absence]:
    a = get_absence(session, absence_id, ctx)
    if not a:
        return None
    new_start, new_end = start or a.start_date, end or a.end_date
    if new_end < new_start:
        raise ValueError("La data di fine non può precedere quella di inizio")
    a.start_date, a.end_date = new_start, new_end
    if description is not None:
        a.description = description.strip() or None
    session.add(a)
    session.commit()
    session.refresh(a)
    return a


def delete_absence(session: Session, absence_id: int, ctx: str) -> bool:
    a = get_absence(session, absence_id, ctx)
    if not a:
        return False
    session.delete(a)
    session.commit()
    return True


# ── viste derivate ─────────────────────────────────────────────────────────────

def absences_payload(session: Session, ctx: str) -> list[dict]:
    """Assenze con tutto ciò che serve a disegnarle nel Gantt: persona, colore e progetti interessati
    (None = tutti, per chi lavora su tutti i progetti)."""
    people = {p.id: p for p in get_people(session, ctx)}
    assigned: dict[int, list[int]] = {}
    for pp in session.exec(select(PersonProject)).all():
        assigned.setdefault(pp.person_id, []).append(pp.project_id)
    out = []
    for a in get_absences(session, ctx):
        p = people.get(a.person_id)
        if not p:
            continue
        out.append({
            "id": a.id, "person_id": p.id, "person": p.name, "color": p.color,
            "start_date": str(a.start_date), "end_date": str(a.end_date), "description": a.description,
            "project_ids": None if p.all_projects else sorted(assigned.get(p.id, [])),
        })
    return out


def absence_warnings(session: Session, ctx: str, assignees: list[str], days: list[Optional[date]]) -> list[str]:
    """Avvisi quando un task assegnato a qualcuno cade in un giorno in cui quella persona è assente."""
    days = [d for d in days if d]
    if not assignees or not days:
        return []
    people = {p.name.lower(): p for p in get_people(session, ctx)}
    warnings = []
    for name in assignees:
        p = people.get(name.lower())
        if not p:
            continue
        for a in get_absences(session, ctx):
            if a.person_id == p.id and any(a.start_date <= d <= a.end_date for d in days):
                why = f" ({a.description})" if a.description else ""
                warnings.append(f"{p.name} è assente dal {a.start_date.strftime('%d/%m')} al {a.end_date.strftime('%d/%m')}{why}")
                break
    return warnings


def absent_overview(session: Session, ctx: str, today: Optional[date] = None, horizon_days: int = 7) -> list[dict]:
    """Chi è assente oggi o inizia un'assenza nei prossimi `horizon_days` giorni (per Oggi)."""
    today = today or date.today()
    limit = today + timedelta(days=horizon_days)
    people = {p.id: p for p in get_people(session, ctx)}
    rows = []
    for a in get_absences(session, ctx):
        p = people.get(a.person_id)
        if p and a.end_date >= today and a.start_date <= limit:
            rows.append({"person": p.name, "color": p.color, "start_date": str(a.start_date),
                         "end_date": str(a.end_date), "description": a.description,
                         "now": a.start_date <= today})
    return sorted(rows, key=lambda r: (not r["now"], r["start_date"]))


def absences_for_project_scope(session: Session, ctx: str, cliente: Optional[str], project: Optional[str],
                               today: Optional[date] = None, horizon_days: int = 30) -> list[dict]:
    """Assenze (in corso o nei prossimi giorni) di chi lavora sui progetti del cliente/progetto indicato."""
    from db.models import Client
    today = today or date.today()
    gps = session.exec(select(GanttProject).where(GanttProject.context == ctx)).all()
    clients = {c.id: c.name for c in session.exec(select(Client).where(Client.context == ctx)).all()}
    scope_ids = {
        gp.id for gp in gps
        if (not project or gp.name.lower() == project.lower())
        and (not cliente or (clients.get(gp.client_id) or "").lower() == cliente.lower())
    }
    assigned: dict[int, set[int]] = {}
    for pp in session.exec(select(PersonProject)).all():
        assigned.setdefault(pp.person_id, set()).add(pp.project_id)
    people = {p.id: p for p in get_people(session, ctx)}
    limit = today + timedelta(days=horizon_days)
    out = []
    for a in get_absences(session, ctx):
        p = people.get(a.person_id)
        if not p or a.end_date < today or a.start_date > limit:
            continue
        if p.all_projects or (assigned.get(p.id, set()) & scope_ids):
            out.append({"person": p.name, "color": p.color, "start_date": str(a.start_date),
                        "end_date": str(a.end_date), "description": a.description})
    return out
