from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_user, log, require_roles
from ..models import ProjectMember, Role, User
from ..schemas import RegisterIn, RoleIn, TokenOut, UserOut
from ..security import create_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=TokenOut, status_code=201)
def register(data: RegisterIn, db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.email == data.email.lower())):
        raise HTTPException(409, "Пользователь с таким email уже существует")
    first = db.scalar(select(func.count(User.id))) == 0
    user = User(email=data.email.lower(), name=data.name,
                password_hash=hash_password(data.password),
                role=Role.admin if first else Role.artist)  # первый пользователь = админ
    db.add(user)
    db.flush()
    log(db, user, "user.register", "user", user.id)
    db.commit()
    return TokenOut(access_token=create_token(user.id), user=user)


@router.post("/login", response_model=TokenOut)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == form.username.lower()))
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(401, "Неверный email или пароль")
    log(db, user, "user.login", "user", user.id)
    db.commit()
    return TokenOut(access_token=create_token(user.id), user=user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


users_router = APIRouter(prefix="/api/users", tags=["users"])


@users_router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Все пользователи (для добавления в проект): админ, глобальные арт-директора и арт-директора любых проектов."""
    if user.role not in (Role.admin, Role.art_director):
        is_pd = db.scalar(select(ProjectMember.id).where(ProjectMember.user_id == user.id,
                                                         ProjectMember.role == Role.art_director.value))
        if not is_pd:
            raise HTTPException(403, "Недостаточно прав")
    return db.scalars(select(User).order_by(User.id)).all()


@users_router.patch("/{user_id}/role", response_model=UserOut)
def set_role(user_id: int, data: RoleIn, db: Session = Depends(get_db),
             admin: User = Depends(require_roles())):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    old, target.role = target.role, data.role
    log(db, admin, "user.role_change", "user", target.id, old=old.value, new=data.role.value)
    db.commit()
    return target
