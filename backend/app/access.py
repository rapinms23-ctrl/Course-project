"""Права: админ видит всё, остальные работают только в своих проектах и в своей роли внутри каждого."""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ProjectMember, Role, User

MANAGERS = (Role.admin, Role.art_director)


def role_in(db: Session, user: User, project_id: int) -> Role | None:
    if user.role == Role.admin:
        return Role.admin
    r = db.scalar(select(ProjectMember.role).where(
        ProjectMember.project_id == project_id, ProjectMember.user_id == user.id))
    return Role(r) if r else None


def is_member(db: Session, user: User, project_id: int) -> bool:
    return role_in(db, user, project_id) is not None


def assert_member(db: Session, user: User, project_id: int, detail: str = "Проект не найден") -> Role:
    """Для чужого проекта отвечаем 404, а не 403, чтобы не раскрывать, что он существует."""
    r = role_in(db, user, project_id)
    if r is None:
        raise HTTPException(404, detail)
    return r


def need(role: Role, *allowed: Role) -> None:
    """Админ проходит всегда; остальным нужна одна из перечисленных ролей проекта."""
    if role != Role.admin and role not in allowed:
        raise HTTPException(403, "Недостаточно прав")


def default_member_role(user: User) -> Role:
    if user.role in (Role.admin, Role.art_director):
        return Role.art_director
    return Role.client if user.role == Role.client else Role.artist
