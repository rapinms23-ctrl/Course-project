"""Проекты, этапы, задачи, зависимости, участники и согласование заказчиком."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from .. import storage
from ..access import MANAGERS, assert_member, default_member_role, is_member, need, role_in
from ..db import get_db
from ..deps import current_user, log, require_roles
from ..notify import clients_of, managers_of, notify
from ..models import (Asset, AssetVersion, Notification, Project, ProjectMember, Role, Stage, Task,
                      TaskDependency, User)
from ..schemas import (BoardOut, DecisionIn, DependencyIn, MemberIn, MemberOut, MemberRoleIn,
                       MoveIn, ProjectIn, ProjectOut, ReorderIn, ReworkIn, StageIn, StageOut,
                       StagePatch, TaskIn, TaskOut, TaskPatch)

router = APIRouter(prefix="/api", tags=["projects"])

TEMPLATES = {  # (название этапа, этап согласования)
    "character": [("Концепт", False), ("Моделинг", False), ("Текстуры", False),
                  ("Риггинг", False), ("Анимация", False), ("Согласование", True)],
    "environment": [("Концепт", False), ("Блокинг", False), ("Моделинг", False),
                    ("Текстуры и свет", False), ("Сборка сцены", False), ("Согласование", True)],
    "blank": [("К работе", False), ("В работе", False), ("Согласование", True)],
}
MAX_STAGES = 20

# Все задачи, от которых (транзитивно) зависит :start. Нужен для поиска циклов.
UPSTREAM_SQL = text("""
WITH RECURSIVE up(id) AS (
    SELECT depends_on_id FROM task_dependencies WHERE task_id = :start
    UNION
    SELECT d.depends_on_id FROM task_dependencies d JOIN up ON d.task_id = up.id
)
SELECT id FROM up
""")


# ---------------- общие помощники ----------------
def stages_of(db: Session, project_id: int) -> list[Stage]:
    return list(db.scalars(select(Stage).where(Stage.project_id == project_id).order_by(Stage.position)).all())


def approval_stage(db: Session, project_id: int) -> Stage | None:
    return next((s for s in stages_of(db, project_id) if s.is_approval), None)


def get_project_or_404(db: Session, project_id: int, user: User) -> tuple[Project, Role]:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Проект не найден")
    return project, assert_member(db, user, project_id)


def task_ctx(db: Session, task_id: int, user: User) -> tuple[Task, Role]:
    """Задача + роль пользователя в её проекте. Заказчик не видит задачи без отметки «видна заказчику»."""
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Задача не найдена")
    role = assert_member(db, user, task.project_id, "Задача не найдена")
    if role == Role.client and not task.client_visible:
        raise HTTPException(404, "Задача не найдена")
    return task, role


def next_position(db: Session, stage_id: int) -> int:
    return (db.scalar(select(func.max(Task.position)).where(Task.stage_id == stage_id)) or 0) + 1


def assert_wip_free(db: Session, stage: Stage) -> None:
    if stage.wip_limit is None:
        return
    count = db.scalar(select(func.count(Task.id)).where(Task.stage_id == stage.id))
    if count >= stage.wip_limit:
        raise HTTPException(409, f"Превышен WIP-лимит этапа «{stage.name}» ({stage.wip_limit})")


def check_assignee(db: Session, assignee_id: int | None, project_id: int) -> None:
    """Исполнитель — участник проекта, но не заказчик."""
    if assignee_id is None:
        return
    u = db.get(User, assignee_id)
    if not u:
        raise HTTPException(422, "Исполнитель не найден")
    r = role_in(db, u, project_id)
    if r is None:
        raise HTTPException(422, "Исполнитель не участвует в этом проекте")
    if r == Role.client:
        raise HTTPException(422, "Заказчика нельзя назначить исполнителем")


def unfinished_predecessors(db: Session, task: Task) -> list[Task]:
    """Предшественники, которые ещё не дошли до этапа, указанного в зависимости (по умолчанию — до последнего).
    Задача в этапе согласования с запросом доработки не считается дошедшей."""
    stages = stages_of(db, task.project_id)
    pos = {s.id: s.position for s in stages}
    last_pos = stages[-1].position
    appr = next((s.id for s in stages if s.is_approval), None)
    rows = db.execute(select(TaskDependency, Task).join(Task, Task.id == TaskDependency.depends_on_id)
                      .where(TaskDependency.task_id == task.id)).all()
    waiting = []
    for dep, pred in rows:
        need_pos = pos.get(dep.until_stage_id, last_pos) if dep.until_stage_id else last_pos
        reached = pos[pred.stage_id] >= need_pos and not (
            pred.approval_status == "changes" and pred.stage_id == appr)
        if not reached:
            waiting.append(pred)
    return waiting


def assert_can_start(db: Session, task: Task, target: Stage, role: Role) -> None:
    """Исполнитель не может взять задачу в работу (уйти с первого этапа), пока предшественники не дошли до нужного этапа.
    Арт-директор и админ могут переопределить порядок."""
    if role != Role.artist:
        return
    first = stages_of(db, task.project_id)[0]
    if task.stage_id == first.id and target.id != first.id:
        waiting = unfinished_predecessors(db, task)
        if waiting:
            raise HTTPException(409, "Задача заблокирована: ждёт " + ", ".join(f"«{t.title}»" for t in waiting))


def on_stage_change(db: Session, task: Task, target: Stage) -> None:
    """Вход видимой заказчику задачи в этап согласования = «ждёт решения»."""
    if target.is_approval and task.client_visible:
        task.approval_status, task.approval_comment = "pending", ""
        task.approval_by = task.approval_at = None
        task.approval_versions = []
    elif task.approval_status in ("pending", "approved"):
        task.approval_status = "none"   # ушла из этапа согласования; «changes» остаётся, пока задача не вернётся


def recompute_approval(db: Session, project_id: int) -> None:
    """После смены этапа согласования приводим статусы задач в порядок."""
    appr = approval_stage(db, project_id)
    for t in db.scalars(select(Task).where(Task.project_id == project_id)).all():
        if appr and t.stage_id == appr.id and t.client_visible:
            if t.approval_status == "none":
                t.approval_status = "pending"
        elif t.approval_status in ("pending", "approved"):
            t.approval_status = "none"


def latest_version_ids(db: Session, task_id: int) -> list[int]:
    out = []
    for a in db.scalars(select(Asset).where(Asset.task_id == task_id)).all():
        v = db.scalar(select(AssetVersion).where(AssetVersion.asset_id == a.id).order_by(AssetVersion.version.desc()))
        if v:
            out.append(v.id)
    return out


ROLE_LABEL = {Role.art_director: "арт-директор", Role.artist: "исполнитель", Role.client: "заказчик", Role.admin: "администратор"}


def after_stage_change(db: Session, task: Task, old_stage_id: int, old_status: str, actor: User) -> None:
    """Уведомления после переноса задачи: заказчику, если она ждёт его решения, и исполнителям задач, которые разблокировались."""
    if task.approval_status == "pending" and old_status != "pending":
        notify(db, clients_of(db, task.project_id), task.project_id, "approval_requested",
               f"«{task.title}» ждёт вашего решения", task, actor)
    stages = stages_of(db, task.project_id)
    pos = {s.id: s.position for s in stages}
    last_pos = stages[-1].position
    appr = next((s.id for s in stages if s.is_approval), None)

    def reached(dep: TaskDependency, stage_id: int, status: str) -> bool:
        need_pos = pos[dep.until_stage_id] if dep.until_stage_id in pos else last_pos
        return pos[stage_id] >= need_pos and not (status == "changes" and stage_id == appr)

    for dep in db.scalars(select(TaskDependency).where(TaskDependency.depends_on_id == task.id)).all():
        if reached(dep, task.stage_id, task.approval_status) and not reached(dep, old_stage_id, old_status):
            succ = db.get(Task, dep.task_id)
            if succ and succ.assignee_id and not unfinished_predecessors(db, succ):
                notify(db, [succ.assignee_id], succ.project_id, "unblocked",
                       f"«{succ.title}» разблокирована: можно начинать", succ, actor)


# ---------------- проекты ----------------
@router.get("/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = select(Project).order_by(Project.id)
    if user.role != Role.admin:
        q = q.join(ProjectMember, ProjectMember.project_id == Project.id).where(ProjectMember.user_id == user.id)
    return db.scalars(q).all()


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(data: ProjectIn, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(Role.art_director))):
    project = Project(name=data.name, description=data.description, owner_id=user.id)
    project.stages = [Stage(name=n, position=i, is_approval=a) for i, (n, a) in enumerate(TEMPLATES[data.template])]
    db.add(project)
    db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=user.id, role=Role.art_director.value))
    log(db, user, "project.create", "project", project.id, name=project.name, template=data.template)
    db.commit()
    return project


@router.get("/projects/{project_id}/board", response_model=BoardOut)
def board(project_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project, role = get_project_or_404(db, project_id, user)
    tasks = list(db.scalars(select(Task).where(Task.project_id == project_id)
                            .order_by(Task.position, Task.id)).all())
    edges = list(db.scalars(select(TaskDependency).join(Task, Task.id == TaskDependency.task_id)
                            .where(Task.project_id == project_id)).all())
    if role == Role.client:   # заказчик видит все этапы, но только отмеченные для него задачи
        tasks = [t for t in tasks if t.client_visible]
        edges = []
    return BoardOut(project=project, stages=project.stages, tasks=tasks, dependencies=edges, my_role=role)


# ---------------- этапы ----------------
def renumber(stages: list[Stage]) -> None:
    for i, s in enumerate(stages):
        s.position = i


def set_approval(db: Session, project_id: int, stage: Stage | None) -> None:
    for s in stages_of(db, project_id):
        s.is_approval = stage is not None and s.id == stage.id


@router.post("/projects/{project_id}/stages", response_model=StageOut, status_code=201)
def add_stage(project_id: int, data: StageIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _, role = get_project_or_404(db, project_id, user)
    need(role, Role.art_director)
    stages = stages_of(db, project_id)
    if len(stages) >= MAX_STAGES:
        raise HTTPException(409, f"В проекте не может быть больше {MAX_STAGES} этапов")
    name = data.name.strip()
    if not name:
        raise HTTPException(422, "Название этапа не может быть пустым")
    # по умолчанию новый этап встаёт перед этапом согласования
    idx = min(data.position, len(stages)) if data.position is not None else next(
        (i for i, s in enumerate(stages) if s.is_approval), len(stages))
    stage = Stage(project_id=project_id, name=name, position=idx, wip_limit=data.wip_limit, is_approval=False)
    db.add(stage)
    stages.insert(idx, stage)
    renumber(stages)
    db.flush()
    if data.is_approval:
        set_approval(db, project_id, stage)
        db.flush()
        recompute_approval(db, project_id)
    log(db, user, "stage.add", "stage", stage.id, name=name)
    db.commit()
    return stage


@router.patch("/stages/{stage_id}", response_model=StageOut)
def update_stage(stage_id: int, data: StagePatch, db: Session = Depends(get_db), user: User = Depends(current_user)):
    stage = db.get(Stage, stage_id)
    if not stage:
        raise HTTPException(404, "Этап не найден")
    need(assert_member(db, user, stage.project_id, "Этап не найден"), Role.art_director)
    changes = data.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        name = changes["name"].strip()
        if not name:
            raise HTTPException(422, "Название этапа не может быть пустым")
        stage.name = name
    if "wip_limit" in changes:
        stage.wip_limit = changes["wip_limit"]
    if changes.get("is_approval") is not None:
        if changes["is_approval"]:
            set_approval(db, stage.project_id, stage)
        else:
            stage.is_approval = False
        db.flush()
        recompute_approval(db, stage.project_id)
    log(db, user, "stage.update", "stage", stage.id, **{k: v for k, v in changes.items()})
    db.commit()
    return stage


@router.delete("/stages/{stage_id}", status_code=204)
def delete_stage(stage_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    stage = db.get(Stage, stage_id)
    if not stage:
        raise HTTPException(404, "Этап не найден")
    need(assert_member(db, user, stage.project_id, "Этап не найден"), Role.art_director)
    count = db.scalar(select(func.count(Task.id)).where(Task.stage_id == stage.id))
    if count:
        raise HTTPException(409, f"В этапе {count} задач: перенесите их перед удалением")
    stages = stages_of(db, stage.project_id)
    if len(stages) <= 1:
        raise HTTPException(409, "Нельзя удалить единственный этап")
    db.execute(update(TaskDependency).where(TaskDependency.until_stage_id == stage.id).values(until_stage_id=None))
    log(db, user, "stage.delete", "stage", stage.id, name=stage.name)
    project_id = stage.project_id
    db.delete(stage)
    db.flush()
    renumber([s for s in stages if s.id != stage_id])
    recompute_approval(db, project_id)
    db.commit()


@router.post("/projects/{project_id}/stages/reorder", response_model=list[StageOut])
def reorder_stages(project_id: int, data: ReorderIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _, role = get_project_or_404(db, project_id, user)
    need(role, Role.art_director)
    stages = stages_of(db, project_id)
    if sorted(data.ids) != sorted(s.id for s in stages):
        raise HTTPException(422, "Список этапов не совпадает с этапами проекта")
    by_id = {s.id: s for s in stages}
    renumber([by_id[i] for i in data.ids])
    log(db, user, "stage.reorder", "project", project_id, ids=data.ids)
    db.commit()
    return stages_of(db, project_id)


# ---------------- задачи ----------------
@router.post("/projects/{project_id}/tasks", response_model=TaskOut, status_code=201)
def create_task(project_id: int, data: TaskIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project, role = get_project_or_404(db, project_id, user)
    stages = project.stages
    if role == Role.client:
        # запрос заказчика: всегда в первый этап, без исполнителя, виден заказчику
        task = Task(project_id=project_id, stage_id=stages[0].id, title=data.title, description=data.description,
                    creator_id=user.id, position=next_position(db, stages[0].id),
                    client_visible=True, from_client=True)
        db.add(task)
        db.flush()
        notify(db, managers_of(db, project_id), project_id, "request", f"Новый запрос заказчика: «{task.title}»", task, user)
        log(db, user, "task.request", "task", task.id)
        db.commit()
        return task
    need(role, Role.art_director, Role.artist)
    if role == Role.artist and (data.assignee_id is not None or data.client_visible):
        raise HTTPException(403, "Назначать исполнителей и открывать задачи заказчику может арт-директор")
    check_assignee(db, data.assignee_id, project_id)
    stage = next((s for s in stages if s.id == (data.stage_id or stages[0].id)), None)
    if not stage:
        raise HTTPException(422, "Этап не принадлежит проекту")
    assert_wip_free(db, stage)
    task = Task(project_id=project_id, stage_id=stage.id, title=data.title, description=data.description,
                assignee_id=data.assignee_id, story_points=data.story_points, due_date=data.due_date, attrs=data.attrs,
                creator_id=user.id, position=next_position(db, stage.id), client_visible=data.client_visible,
                approval_status="pending" if stage.is_approval and data.client_visible else "none")
    db.add(task)
    db.flush()
    notify(db, [task.assignee_id], project_id, "assigned", f"Вам назначена задача «{task.title}»", task, user)
    log(db, user, "task.create", "task", task.id, stage_id=stage.id)
    db.commit()
    return task


@router.patch("/tasks/{task_id}", response_model=TaskOut)
def update_task(task_id: int, data: TaskPatch, db: Session = Depends(get_db), user: User = Depends(current_user)):
    task, role = task_ctx(db, task_id, user)
    need(role, Role.art_director, Role.artist)
    manager = role in MANAGERS
    if not manager and user.id not in (task.creator_id, task.assignee_id):
        raise HTTPException(403, "Исполнитель может менять только свои задачи")
    changes = data.model_dump(exclude_unset=True)
    old_assignee, old_stage, old_status = task.assignee_id, task.stage_id, task.approval_status
    if "title" in changes:
        title = (changes["title"] or "").strip()
        if not title:
            raise HTTPException(422, "Название задачи не может быть пустым")
        changes["title"] = title
    if "description" in changes and changes["description"] is None:
        changes["description"] = ""
    if not manager and any(k in changes for k in ("assignee_id", "client_visible", "allow_download")):
        raise HTTPException(403, "Это может менять только арт-директор")
    if "assignee_id" in changes:
        check_assignee(db, changes["assignee_id"], task.project_id)
    if "stage_id" in changes:
        stage = db.get(Stage, changes["stage_id"])
        if not stage or stage.project_id != task.project_id:
            raise HTTPException(422, "Этап не принадлежит проекту")
        if stage.id != task.stage_id:
            assert_wip_free(db, stage)
            assert_can_start(db, task, stage, role)
            task.position = next_position(db, stage.id)  # в конец новой колонки
            on_stage_change(db, task, stage)
    for k, v in changes.items():
        setattr(task, k, v)
    if "client_visible" in changes:
        appr = approval_stage(db, task.project_id)
        if not task.client_visible:
            task.approval_status = "none"
        elif appr and task.stage_id == appr.id and task.approval_status == "none":
            task.approval_status = "pending"
    if task.assignee_id and task.assignee_id != old_assignee:
        notify(db, [task.assignee_id], task.project_id, "assigned", f"Вам назначена задача «{task.title}»", task, user)
    if task.stage_id != old_stage:
        after_stage_change(db, task, old_stage, old_status, user)
    elif "client_visible" in changes and task.approval_status == "pending" and old_status != "pending":
        notify(db, clients_of(db, task.project_id), task.project_id, "approval_requested",
               f"«{task.title}» ждёт вашего решения", task, user)
    log(db, user, "task.update", "task", task.id, **{k: v for k, v in changes.items() if k != "attrs"})
    db.commit()
    return task


@router.post("/tasks/{task_id}/move", response_model=TaskOut)
def move_task(task_id: int, data: MoveIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Перенос карточки в этап на заданную позицию; порядок колонки пересчитывается."""
    task, role = task_ctx(db, task_id, user)
    need(role, Role.art_director, Role.artist)
    if role == Role.artist and user.id not in (task.creator_id, task.assignee_id):
        raise HTTPException(403, "Исполнитель может менять только свои задачи")
    stage = db.get(Stage, data.stage_id)
    if not stage or stage.project_id != task.project_id:
        raise HTTPException(422, "Этап не принадлежит проекту")
    old_stage, old_status = task.stage_id, task.approval_status
    if stage.id != old_stage:
        assert_wip_free(db, stage)
        assert_can_start(db, task, stage, role)
    siblings = list(db.scalars(select(Task).where(Task.stage_id == stage.id, Task.id != task.id)
                               .order_by(Task.position, Task.id)).all())
    siblings.insert(min(data.index, len(siblings)), task)
    task.stage_id = stage.id
    if old_stage != stage.id:
        on_stage_change(db, task, stage)
    for i, t in enumerate(siblings):
        t.position = i
    if old_stage != stage.id:
        after_stage_change(db, task, old_stage, old_status, user)
    log(db, user, "task.move", "task", task.id, from_stage=old_stage, to_stage=stage.id, index=data.index)
    db.commit()
    return task


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, confirm: bool = False, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    task, role = task_ctx(db, task_id, user)
    need(role, Role.art_director)
    linked = db.scalars(select(TaskDependency).where(
        (TaskDependency.task_id == task_id) | (TaskDependency.depends_on_id == task_id))).all()
    if linked and not confirm:  # FR-4: блокируем и просим подтверждение
        raise HTTPException(409, f"У задачи {len(linked)} связей с другими этапами. "
                                 "Повторите запрос с confirm=true, чтобы удалить вместе со связями.")
    log(db, user, "task.delete", "task", task_id, links=len(linked))
    assets = list(db.scalars(select(Asset).where(Asset.task_id == task_id)).all())
    keys = [v.s3_key for a in assets for v in a.versions]
    db.execute(delete(TaskDependency).where(
        (TaskDependency.task_id == task_id) | (TaskDependency.depends_on_id == task_id)))
    db.execute(delete(Notification).where(Notification.task_id == task_id))
    for a in assets:        # версии удаляются вместе с моделью
        db.delete(a)
    db.delete(task)
    db.commit()
    for key in keys:        # файлы чистим после успешного коммита
        try:
            storage.delete(key)
        except Exception:
            pass


# ---------------- зависимости ----------------
@router.post("/tasks/{task_id}/dependencies", status_code=201)
def add_dependency(task_id: int, data: DependencyIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    task, role = task_ctx(db, task_id, user)
    need(role, Role.art_director)
    dep, _ = task_ctx(db, data.depends_on_id, user)
    if task.id == dep.id:
        raise HTTPException(422, "Задача не может зависеть от самой себя")
    if task.project_id != dep.project_id:
        raise HTTPException(422, "Задачи из разных проектов")
    if data.until_stage_id is not None:
        st = db.get(Stage, data.until_stage_id)
        if not st or st.project_id != task.project_id:
            raise HTTPException(422, "Этап не принадлежит проекту")
    # цикл возникнет, если dep уже (транзитивно) зависит от task
    if task.id in {r[0] for r in db.execute(UPSTREAM_SQL, {"start": dep.id})}:
        raise HTTPException(409, "Зависимость создаст цикл в графе задач")
    existing = db.scalar(select(TaskDependency).where(TaskDependency.task_id == task.id,
                                                     TaskDependency.depends_on_id == dep.id))
    if existing:
        existing.until_stage_id = data.until_stage_id
    else:
        db.add(TaskDependency(task_id=task.id, depends_on_id=dep.id, until_stage_id=data.until_stage_id))
    log(db, user, "dependency.add", "task", task.id, depends_on=dep.id, until_stage=data.until_stage_id)
    db.commit()
    return {"task_id": task.id, "depends_on_id": dep.id, "until_stage_id": data.until_stage_id}


@router.delete("/tasks/{task_id}/dependencies/{depends_on_id}", status_code=204)
def remove_dependency(task_id: int, depends_on_id: int, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    task, role = task_ctx(db, task_id, user)
    need(role, Role.art_director)
    row = db.scalar(select(TaskDependency).where(TaskDependency.task_id == task_id,
                                                 TaskDependency.depends_on_id == depends_on_id))
    if not row:
        raise HTTPException(404, "Зависимость не найдена")
    log(db, user, "dependency.remove", "task", task_id, depends_on=depends_on_id)
    db.delete(row)
    db.commit()


@router.get("/tasks/{task_id}/dependencies")
def list_dependencies(task_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    task, role = task_ctx(db, task_id, user)
    need(role, Role.art_director, Role.artist)
    return [r.depends_on_id for r in db.scalars(select(TaskDependency).where(TaskDependency.task_id == task_id)).all()]


# ---------------- участники ----------------
def member_list(db: Session, project_id: int) -> list[MemberOut]:
    rows = db.execute(select(User, ProjectMember.role).join(ProjectMember, ProjectMember.user_id == User.id)
                      .where(ProjectMember.project_id == project_id).order_by(User.id)).all()
    return [MemberOut(id=u.id, email=u.email, name=u.name, role=Role(r), global_role=u.role) for u, r in rows]


@router.get("/projects/{project_id}/members", response_model=list[MemberOut])
def list_members(project_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _, role = get_project_or_404(db, project_id, user)
    if role == Role.client:
        raise HTTPException(403, "Недостаточно прав")
    return member_list(db, project_id)


@router.post("/projects/{project_id}/members", response_model=list[MemberOut], status_code=201)
def add_member(project_id: int, data: MemberIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project, role = get_project_or_404(db, project_id, user)
    need(role, Role.art_director)
    target = db.get(User, data.user_id)
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    if data.role == Role.admin:
        raise HTTPException(422, "Администратором в проекте назначить нельзя")
    new_role = (data.role or default_member_role(target)).value
    row = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project_id,
                                                ProjectMember.user_id == target.id))
    if row is None:
        db.add(ProjectMember(project_id=project_id, user_id=target.id, role=new_role))
        db.flush()   # уведомление проверяет членство, строка должна уже быть в базе
        notify(db, [target.id], project_id, "member", f"Вас добавили в проект «{project.name}» как {ROLE_LABEL[Role(new_role)]}", None, user, allow_client=True)
        log(db, user, "member.add", "project", project_id, user_id=target.id, role=new_role)
        db.commit()
    return member_list(db, project_id)   # повторное добавление безвредно, роль у существующего не трогаем


@router.patch("/projects/{project_id}/members/{user_id}", response_model=list[MemberOut])
def set_member_role(project_id: int, user_id: int, data: MemberRoleIn, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    project, role = get_project_or_404(db, project_id, user)
    need(role, Role.art_director)
    if data.role == Role.admin:
        raise HTTPException(422, "Администратором в проекте назначить нельзя")
    if user_id == project.owner_id:
        raise HTTPException(409, "Роль владельца проекта менять нельзя")
    row = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project_id,
                                                ProjectMember.user_id == user_id))
    if not row:
        raise HTTPException(404, "Пользователь не участвует в проекте")
    old, row.role = row.role, data.role.value
    if data.role == Role.client:   # заказчик не может быть исполнителем
        db.execute(update(Task).where(Task.project_id == project_id, Task.assignee_id == user_id)
                   .values(assignee_id=None))
    notify(db, [user_id], project_id, "member", f"Ваша роль в проекте «{project.name}» изменена: {ROLE_LABEL[data.role]}", None, user, allow_client=True)
    log(db, user, "member.role", "project", project_id, user_id=user_id, old=old, new=row.role)
    db.commit()
    return member_list(db, project_id)


@router.delete("/projects/{project_id}/members/{user_id}", response_model=list[MemberOut])
def remove_member(project_id: int, user_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project, role = get_project_or_404(db, project_id, user)
    need(role, Role.art_director)
    if user_id == project.owner_id:
        raise HTTPException(409, "Нельзя убрать владельца проекта")
    row = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project_id,
                                                ProjectMember.user_id == user_id))
    if not row:
        raise HTTPException(404, "Пользователь не участвует в проекте")
    released = db.execute(update(Task).where(Task.project_id == project_id, Task.assignee_id == user_id)
                          .values(assignee_id=None)).rowcount
    log(db, user, "member.remove", "project", project_id, user_id=user_id, unassigned=released)
    db.delete(row)
    db.commit()
    return member_list(db, project_id)


# ---------------- согласование заказчиком ----------------
@router.post("/tasks/{task_id}/approval", response_model=TaskOut)
def decide(task_id: int, data: DecisionIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Заказчик принимает результат или просит доработку (комментарий обязателен).
    Решение привязано к версиям моделей: если после просмотра загрузили новую, его нужно принять заново."""
    task, role = task_ctx(db, task_id, user)
    need(role, Role.client)
    if task.approval_status != "pending":
        raise HTTPException(409, "Задача сейчас не ожидает согласования")
    latest = sorted(latest_version_ids(db, task.id))
    if sorted(data.versions) != latest:
        raise HTTPException(409, "Загружена новая версия модели: обновите панель и проверьте её перед решением")
    comment = data.comment.strip()
    if data.decision == "changes":
        if not comment:
            raise HTTPException(422, "Опишите, что нужно доработать")
        task.approval_status = "changes"   # остаётся в этапе согласования, пока арт-директор не решит, куда её вернуть
    else:
        task.approval_status = "approved"
    task.approval_comment = comment
    task.approval_by = user.id
    task.approval_at = datetime.now(timezone.utc)
    task.approval_versions = latest
    who = [task.assignee_id, *managers_of(db, task.project_id)]
    if data.decision == "approve":
        notify(db, who, task.project_id, "approved", f"Заказчик принял «{task.title}»", task, user)
    else:
        notify(db, who, task.project_id, "changes_requested", f"Заказчик просит доработку по «{task.title}»: {comment[:150]}", task, user)
    log(db, user, f"approval.{data.decision}", "task", task.id, comment=comment, versions=latest)
    db.commit()
    return task


@router.post("/tasks/{task_id}/rework", response_model=TaskOut)
def rework(task_id: int, data: ReworkIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Арт-директор читает замечание заказчика и выбирает этап, с которого начинается доработка."""
    task, role = task_ctx(db, task_id, user)
    need(role, Role.art_director)
    appr = approval_stage(db, task.project_id)
    if task.approval_status != "changes" or not appr or task.stage_id != appr.id:
        raise HTTPException(409, "У задачи нет запроса на доработку, ожидающего решения")
    stage = db.get(Stage, data.stage_id)
    if not stage or stage.project_id != task.project_id:
        raise HTTPException(422, "Этап не принадлежит проекту")
    if stage.id == appr.id:
        raise HTTPException(422, "Выберите этап, с которого начнётся доработка")
    task.stage_id = stage.id   # WIP-лимит не проверяется: это возврат уже начатой работы
    task.position = next_position(db, stage.id)
    notify(db, [task.assignee_id], task.project_id, "rework",
           f"«{task.title}» возвращена на доработку в этап «{stage.name}»: {task.approval_comment[:150]}", task, user)
    notify(db, clients_of(db, task.project_id), task.project_id, "rework",
           f"Ваше замечание по «{task.title}» принято: задача возвращена в этап «{stage.name}»", task, user)
    log(db, user, "task.rework", "task", task.id, to_stage=stage.id, comment=task.approval_comment)
    db.commit()
    return task
