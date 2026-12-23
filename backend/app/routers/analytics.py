from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import need
from ..analytics import DECISIONS, STAGE_ACTIONS, build
from ..db import get_db
from ..deps import current_user
from ..models import ActivityLog, Role, Task, User
from .projects import get_project_or_404, stages_of

router = APIRouter(prefix="/api", tags=["analytics"])


def _naive_utc(dt: datetime) -> datetime:
    """SQLite отдаёт время без пояса, PostgreSQL с поясом: приводим к одному виду (UTC без пояса)."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


@router.get("/projects/{project_id}/analytics")
def project_analytics(project_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Сводка по проекту для арт-директора: время в этапах, узкие места, загрузка, сроки, согласование."""
    _, role = get_project_or_404(db, project_id, user)
    need(role, Role.art_director)
    stages = stages_of(db, project_id)
    tasks = list(db.scalars(select(Task).where(Task.project_id == project_id)).all())
    ids = [t.id for t in tasks]
    events = db.scalars(select(ActivityLog).where(
        ActivityLog.entity == "task", ActivityLog.entity_id.in_(ids or [0]),
        ActivityLog.action.in_([*STAGE_ACTIONS, *DECISIONS])).order_by(ActivityLog.created_at, ActivityLog.id)).all()
    names = {u.id: u.name for u in db.scalars(select(User).where(
        User.id.in_({t.assignee_id for t in tasks if t.assignee_id} or {0}))).all()}
    return build(
        stages=[{"id": s.id, "name": s.name, "position": s.position, "wip_limit": s.wip_limit,
                 "is_approval": s.is_approval} for s in stages],
        tasks=[{"id": t.id, "title": t.title, "stage_id": t.stage_id, "assignee_id": t.assignee_id,
                "story_points": t.story_points, "due_date": t.due_date, "created_at": _naive_utc(t.created_at),
                "approval_status": t.approval_status} for t in tasks],
        events=[{"task_id": e.entity_id, "action": e.action, "at": _naive_utc(e.created_at), "payload": e.payload or {}}
                for e in events],
        names=names, now=datetime.now(timezone.utc).replace(tzinfo=None))
