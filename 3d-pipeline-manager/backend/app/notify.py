"""Внутренние уведомления: кому, о чём и как не раскрыть лишнего заказчику."""
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Notification, ProjectMember, Task, User


def _with_role(db: Session, project_id: int, role: str) -> list[int]:
    return list(db.scalars(select(ProjectMember.user_id).where(
        ProjectMember.project_id == project_id, ProjectMember.role == role)).all())


def managers_of(db: Session, project_id: int) -> list[int]:
    return _with_role(db, project_id, "art_director")


def clients_of(db: Session, project_id: int) -> list[int]:
    return _with_role(db, project_id, "client")


def notify(db: Session, recipients: Iterable[int | None], project_id: int, kind: str, text: str,
           task: Task | None = None, actor: User | None = None, allow_client: bool = False) -> None:
    """Автору действия уведомление не отправляется. Получить его могут только участники проекта,
    а заказчик только если речь о задаче, открытой ему (allow_client — для уведомлений о нём самом)."""
    ids = {i for i in recipients if i is not None and (actor is None or i != actor.id)}
    if not ids:
        return
    roles = dict(db.execute(select(ProjectMember.user_id, ProjectMember.role).where(
        ProjectMember.project_id == project_id, ProjectMember.user_id.in_(ids))).all())
    for uid in sorted(ids):
        role = roles.get(uid)
        if role is None:
            continue
        if role == "client" and not allow_client and not (task is not None and task.client_visible):
            continue
        db.add(Notification(user_id=uid, project_id=project_id, task_id=task.id if task else None,
                            kind=kind, text=text[:500]))
