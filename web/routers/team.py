"""Team: persone, progetti a cui lavorano e assenze."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import select

from db import team
from db.engine import get_session
from db.models import Client, GanttProject
from web.deps import get_ctx

router = APIRouter()


def _date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"{field}: data non valida (usa YYYY-MM-DD)")


def _absence_dict(a) -> dict:
    return {"id": a.id, "person_id": a.person_id, "description": a.description,
            "start_date": str(a.start_date), "end_date": str(a.end_date)}


def _person_dict(session, p, absences_by_person) -> dict:
    return {"id": p.id, "name": p.name, "color": p.color, "all_projects": p.all_projects,
            "project_ids": team.get_person_project_ids(session, p.id),
            "absences": [_absence_dict(a) for a in absences_by_person.get(p.id, [])]}


class PersonBody(BaseModel):
    name: Optional[str] = None
    color: Optional[str] = None
    all_projects: Optional[bool] = None


class ProjectsBody(BaseModel):
    project_ids: list[int]


class AbsenceBody(BaseModel):
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    description: Optional[str] = None


@router.get("/api/team")
async def api_team(request: Request):
    ctx = get_ctx(request)
    with get_session() as session:
        absences: dict[int, list] = {}
        for a in team.get_absences(session, ctx):
            absences.setdefault(a.person_id, []).append(a)
        clients = {c.id: c.name for c in session.exec(select(Client).where(Client.context == ctx)).all()}
        projects = [{"id": gp.id, "name": gp.name, "cliente": clients.get(gp.client_id)}
                    for gp in session.exec(select(GanttProject).where(
                        GanttProject.context == ctx, GanttProject.archived == False)).all()]  # noqa: E712
        projects.sort(key=lambda p: ((p["cliente"] or "~").lower(), p["name"].lower()))
        return {"people": [_person_dict(session, p, absences) for p in team.get_people(session, ctx)],
                "projects": projects, "palette": team.PALETTE}


@router.post("/api/team/people", status_code=201)
async def api_add_person(request: Request, body: PersonBody):
    ctx = get_ctx(request)
    with get_session() as session:
        try:
            p = team.add_person(session, ctx, body.name or "", body.color, bool(body.all_projects))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _person_dict(session, p, {})


@router.patch("/api/team/people/{person_id}")
async def api_edit_person(person_id: int, request: Request, body: PersonBody):
    ctx = get_ctx(request)
    with get_session() as session:
        try:
            p = team.edit_person(session, person_id, ctx, body.name, body.color, body.all_projects)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not p:
            raise HTTPException(status_code=404, detail="Persona non trovata")
        absences = {p.id: [a for a in team.get_absences(session, ctx) if a.person_id == p.id]}
        return _person_dict(session, p, absences)


@router.delete("/api/team/people/{person_id}", status_code=204)
async def api_delete_person(person_id: int, request: Request):
    ctx = get_ctx(request)
    with get_session() as session:
        if not team.delete_person(session, person_id, ctx):
            raise HTTPException(status_code=404, detail="Persona non trovata")


@router.put("/api/team/people/{person_id}/projects")
async def api_set_person_projects(person_id: int, request: Request, body: ProjectsBody):
    ctx = get_ctx(request)
    with get_session() as session:
        try:
            ids = team.set_person_projects(session, person_id, ctx, body.project_ids)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if ids is None:
            raise HTTPException(status_code=404, detail="Persona non trovata")
        return {"project_ids": ids}


@router.post("/api/team/people/{person_id}/absences", status_code=201)
async def api_add_absence(person_id: int, request: Request, body: AbsenceBody):
    ctx = get_ctx(request)
    start = _date(body.start_date or "", "start_date")
    end = _date(body.end_date or body.start_date or "", "end_date")
    with get_session() as session:
        try:
            a = team.add_absence(session, ctx, person_id, start, end, body.description)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not a:
            raise HTTPException(status_code=404, detail="Persona non trovata")
        return _absence_dict(a)


@router.patch("/api/team/absences/{absence_id}")
async def api_edit_absence(absence_id: int, request: Request, body: AbsenceBody):
    ctx = get_ctx(request)
    start = _date(body.start_date, "start_date") if body.start_date else None
    end = _date(body.end_date, "end_date") if body.end_date else None
    with get_session() as session:
        try:
            a = team.edit_absence(session, absence_id, ctx, start, end, body.description)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not a:
            raise HTTPException(status_code=404, detail="Assenza non trovata")
        return _absence_dict(a)


@router.delete("/api/team/absences/{absence_id}", status_code=204)
async def api_delete_absence(absence_id: int, request: Request):
    ctx = get_ctx(request)
    with get_session() as session:
        if not team.delete_absence(session, absence_id, ctx):
            raise HTTPException(status_code=404, detail="Assenza non trovata")
