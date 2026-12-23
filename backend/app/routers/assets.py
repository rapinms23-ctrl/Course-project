import hashlib
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import storage
from ..access import assert_member, need
from ..db import get_db
from ..deps import current_user, log
from ..notify import clients_of, managers_of, notify
from ..models import Asset, AssetVersion, Pin, PinReply, Role, Task, User
from ..schemas import AssetOut, PinIn, PinOut, ReplyIn, ReplyOut

router = APIRouter(prefix="/api", tags=["assets"])

MAX_VERSIONS = 10          # храним последние 10 итераций
MAX_PINS = 20              # до 20 пинов на версию модели
MAX_BYTES = 100 * 1024 * 1024


def get_task(db: Session, task_id: int) -> Task:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Задача не найдена")
    return task


def access(db: Session, user: User, task: Task) -> Role:
    """Роль в проекте. Заказчик видит модели только тех задач, что открыты ему."""
    role = assert_member(db, user, task.project_id, "Задача не найдена")
    if role == Role.client and not task.client_visible:
        raise HTTPException(404, "Задача не найдена")
    return role


def load_version(db: Session, vid: int, user: User) -> tuple[AssetVersion, Task, Role]:
    v = db.get(AssetVersion, vid)
    if not v:
        raise HTTPException(404, "Версия не найдена")
    task = get_task(db, v.asset.task_id)
    return v, task, access(db, user, task)


@router.get("/tasks/{task_id}/assets", response_model=list[AssetOut])
def list_assets(task_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    task = get_task(db, task_id)
    access(db, user, task)
    return db.scalars(select(Asset).where(Asset.task_id == task_id).order_by(Asset.id)).all()


@router.post("/tasks/{task_id}/assets", response_model=AssetOut, status_code=201)
async def upload(task_id: int, file: UploadFile = File(...),
                 asset_id: int | None = Form(None), name: str | None = Form(None),
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    task = get_task(db, task_id)
    role = access(db, user, task)
    need(role, Role.art_director, Role.artist)
    if role == Role.artist and user.id not in (task.creator_id, task.assignee_id):
        raise HTTPException(403, "Исполнитель может загружать файлы только в свои задачи")
    filename = file.filename or "model.glb"
    if not filename.lower().endswith(".glb"):
        raise HTTPException(422, "В MVP принимаются только файлы .glb (остальные форматы — через конвертер)")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Файл больше 100 МБ")
    if data[:4] != b"glTF":
        raise HTTPException(422, "Файл не является корректным GLB")

    if asset_id:
        asset = db.get(Asset, asset_id)
        if not asset or asset.task_id != task_id:
            raise HTTPException(404, "Модель не найдена в этой задаче")
    else:
        asset = Asset(task_id=task_id, name=(name or filename)[:200])
        db.add(asset)
        db.flush()

    version_no = (db.scalar(select(func.max(AssetVersion.version)).where(
        AssetVersion.asset_id == asset.id)) or 0) + 1
    sha = hashlib.sha256(data).hexdigest()
    key = f"assets/{asset.id}/v{version_no}-{sha[:12]}.glb"
    try:
        storage.put(key, data)
    except Exception:
        raise HTTPException(502, "Хранилище файлов недоступно")
    db.add(AssetVersion(asset_id=asset.id, version=version_no, s3_key=key, sha256=sha,
                        size_bytes=len(data), uploaded_by=user.id))
    db.flush()
    db.refresh(asset)

    for old in asset.versions[:-MAX_VERSIONS]:   # удаляем самые старые версии
        try:
            storage.delete(old.s3_key)
        except Exception:
            pass
        db.delete(old)
    if task.approval_status == "pending":   # решение привязано к версии: заказчику нужно проверить новую
        notify(db, clients_of(db, task.project_id), task.project_id, "version",
               f"К «{task.title}» загружена новая версия модели: решение нужно принять заново", task, user)
    log(db, user, "asset.upload", "asset", asset.id, version=version_no, size=len(data))
    db.commit()
    db.refresh(asset)
    return asset


def _file_response(version: AssetVersion, disposition: str) -> StreamingResponse:
    try:
        obj = storage.get(version.s3_key)
    except Exception:
        raise HTTPException(502, "Хранилище файлов недоступно")
    return StreamingResponse(
        obj["Body"].iter_chunks(65536), media_type="model/gltf-binary",
        headers={"Cache-Control": "no-store", "Content-Disposition": disposition,
                 "X-Content-Type-Options": "nosniff", "Content-Length": str(version.size_bytes)})


@router.get("/asset-versions/{vid}/stream")
def stream(vid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Просмотр: геометрия идёт через бэкенд с токеном, прямой ссылки на хранилище нет."""
    version, task, role = load_version(db, vid, user)
    log(db, user, "asset.view", "asset_version", vid)
    db.commit()
    return _file_response(version, "inline")


@router.get("/asset-versions/{vid}/download")
def download(vid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Скачивание. Сотрудники берут любую версию, заказчик только последнюю и только если это разрешено."""
    version, task, role = load_version(db, vid, user)
    if role == Role.client:
        if not task.allow_download:
            raise HTTPException(403, "Скачивание этой модели для заказчика отключено")
        if version.version != max(v.version for v in version.asset.versions):
            raise HTTPException(403, "Заказчик может скачать только последнюю версию")
    log(db, user, "asset.download", "asset_version", vid, version=version.version, role=role.value)
    db.commit()
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", re.sub(r"\.glb$", "", version.asset.name, flags=re.I)).strip("_") or "model"
    return _file_response(version, f'attachment; filename="{base}_v{version.version}.glb"')


# ---------------- метки и ответы ----------------
def pin_out(db: Session, p: Pin) -> PinOut:
    author = db.get(User, p.author_id)
    replies = db.scalars(select(PinReply).where(PinReply.pin_id == p.id).order_by(PinReply.id)).all()
    out = []
    for r in replies:
        a = db.get(User, r.author_id)
        out.append(ReplyOut(id=r.id, author_name=a.name if a else "?", text=r.text, created_at=r.created_at))
    return PinOut(id=p.id, author_id=p.author_id, author_name=author.name if author else "?",
                  x=p.x, y=p.y, z=p.z, nx=p.nx, ny=p.ny, nz=p.nz, text=p.text, resolved=p.resolved,
                  replies=out)


def pin_ctx(db: Session, pin_id: int, user: User) -> tuple[Pin, Role]:
    pin = db.get(Pin, pin_id)
    if not pin:
        raise HTTPException(404, "Пин не найден")
    version = db.get(AssetVersion, pin.asset_version_id)
    task = get_task(db, version.asset.task_id)
    try:
        return pin, access(db, user, task)
    except HTTPException:
        raise HTTPException(404, "Пин не найден")


@router.get("/asset-versions/{vid}/pins", response_model=list[PinOut])
def list_pins(vid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    load_version(db, vid, user)
    pins = db.scalars(select(Pin).where(Pin.asset_version_id == vid).order_by(Pin.id)).all()
    return [pin_out(db, p) for p in pins]


@router.post("/asset-versions/{vid}/pins", response_model=PinOut, status_code=201)
def add_pin(vid: int, data: PinIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _, task, role = load_version(db, vid, user)
    need(role, Role.art_director, Role.client)
    count = db.scalar(select(func.count(Pin.id)).where(Pin.asset_version_id == vid))
    if count >= MAX_PINS:
        raise HTTPException(409, f"Достигнут лимит пинов на версию ({MAX_PINS})")
    pin = Pin(asset_version_id=vid, author_id=user.id, x=data.x, y=data.y, z=data.z,
              nx=data.nx, ny=data.ny, nz=data.nz, text=data.text)
    db.add(pin)
    db.flush()
    if role == Role.client:
        notify(db, [*managers_of(db, task.project_id), task.assignee_id], task.project_id, "pin",
               f"Заказчик оставил метку к «{task.title}»: {data.text[:100]}", task, user)
    else:
        notify(db, [task.assignee_id], task.project_id, "pin", f"Новая метка к «{task.title}»: {data.text[:100]}", task, user)
    log(db, user, "pin.create", "pin", pin.id, version_id=vid)
    db.commit()
    return pin_out(db, pin)


@router.post("/pins/{pin_id}/replies", response_model=PinOut, status_code=201)
def add_reply(pin_id: int, data: ReplyIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    pin, role = pin_ctx(db, pin_id, user)
    need(role, Role.art_director, Role.artist, Role.client)
    db.add(PinReply(pin_id=pin.id, author_id=user.id, text=data.text))
    task = get_task(db, db.get(AssetVersion, pin.asset_version_id).asset.task_id)
    earlier = [r.author_id for r in db.scalars(select(PinReply).where(PinReply.pin_id == pin.id)).all()]
    notify(db, [pin.author_id, *earlier], task.project_id, "reply",
           f"Ответ на метку в «{task.title}»: {data.text[:100]}", task, user)
    log(db, user, "pin.reply", "pin", pin.id)
    db.commit()
    return pin_out(db, pin)


@router.patch("/pins/{pin_id}/resolve", response_model=PinOut)
def resolve_pin(pin_id: int, resolved: bool = True, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    pin, role = pin_ctx(db, pin_id, user)
    need(role, Role.art_director, Role.artist)
    pin.resolved = resolved
    log(db, user, "pin.resolve", "pin", pin.id, resolved=resolved)
    db.commit()
    return pin_out(db, pin)
