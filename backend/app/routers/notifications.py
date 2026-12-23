from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user
from ..models import Notification, Project, User
from ..schemas import NotificationOut, ReadIn

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationOut])
def list_notifications(unread: bool = False, db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = (select(Notification, Project.name).join(Project, Project.id == Notification.project_id, isouter=True)
         .where(Notification.user_id == user.id).order_by(Notification.id.desc()).limit(100))
    if unread:
        q = q.where(Notification.read_at.is_(None))
    return [NotificationOut(id=n.id, kind=n.kind, text=n.text, project_id=n.project_id, project_name=name,
                            task_id=n.task_id, created_at=n.created_at, read=n.read_at is not None)
            for n, name in db.execute(q).all()]


@router.get("/unread-count")
def unread_count(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return {"count": db.scalar(select(func.count(Notification.id)).where(
        Notification.user_id == user.id, Notification.read_at.is_(None)))}


@router.post("/read")
def mark_read(data: ReadIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Отмечает прочитанными свои уведомления: перечисленные или все."""
    q = update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if not data.all:
        q = q.where(Notification.id.in_(data.ids))
    n = db.execute(q.values(read_at=datetime.now(timezone.utc))).rowcount
    db.commit()
    return {"marked": n}
