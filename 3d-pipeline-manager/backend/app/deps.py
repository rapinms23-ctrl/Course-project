import json

from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .db import get_db
from .models import ActivityLog, Role, User
from .security import decode_token

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


def current_user(token: str = Depends(oauth2), db: Session = Depends(get_db)) -> User:
    uid = decode_token(token)
    user = db.get(User, uid) if uid else None
    if not user:
        raise HTTPException(401, "Недействительный токен")
    return user


def require_roles(*roles: Role):
    """Зависимость-фабрика: пускает только перечисленные роли (admin всегда проходит)."""
    def checker(user: User = Depends(current_user)) -> User:
        if user.role != Role.admin and user.role not in roles:
            raise HTTPException(403, "Недостаточно прав")
        return user
    return checker


def log(db: Session, user: User | None, action: str, entity: str,
        entity_id: int | None = None, **payload) -> None:
    # даты и прочие не-JSON значения приводим к строкам, чтобы журнал никогда не ломал запрос
    payload = json.loads(json.dumps(payload, default=str))
    db.add(ActivityLog(user_id=user.id if user else None, action=action,
                       entity=entity, entity_id=entity_id, payload=payload))
