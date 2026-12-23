from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from sqlalchemy import inspect, text

from .db import Base, engine
from . import storage
from .routers import analytics, assets, auth, notifications, projects

app = FastAPI(title="3D Pipeline Manager", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","),
                   allow_methods=["*"], allow_headers=["*"])

app.include_router(auth.router)
app.include_router(auth.users_router)
app.include_router(projects.router)
app.include_router(assets.router)
app.include_router(notifications.router)
app.include_router(analytics.router)


def _cols(table: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table)}


def _run(sql: str) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql))


def _add(table: str, col: str, ddl: str) -> bool:
    """Добавляет колонку, если её ещё нет. True, если добавили."""
    if col in _cols(table):
        return False
    _run(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    return True


def migrate():
    """Мини-миграции для баз, созданных старыми версиями (до подключения Alembic)."""
    pg = engine.dialect.name == "postgresql"
    ts = "TIMESTAMP WITH TIME ZONE" if pg else "DATETIME"
    js = "JSONB NOT NULL DEFAULT '[]'::jsonb" if pg else "JSON NOT NULL DEFAULT '[]'"
    if _add("tasks", "position", "INTEGER NOT NULL DEFAULT 0"):
        _run("UPDATE tasks SET position = id")
    for col in ("nx", "ny", "nz"):
        _add("pins", col, "FLOAT")
    added_status = _add("tasks", "approval_status", "VARCHAR(16) NOT NULL DEFAULT 'none'")
    _add("tasks", "approval_comment", "TEXT NOT NULL DEFAULT ''")
    _add("tasks", "approval_by", "INTEGER REFERENCES users(id)")
    _add("tasks", "approval_at", ts)
    if added_status:   # задачи, уже стоящие в последнем этапе, ждут решения заказчика
        _run("UPDATE tasks SET approval_status = 'pending' WHERE stage_id IN ("
             "SELECT s.id FROM stages s WHERE s.position = "
             "(SELECT MAX(s2.position) FROM stages s2 WHERE s2.project_id = s.project_id))")
    if _add("tasks", "client_visible", "BOOLEAN NOT NULL DEFAULT FALSE"):
        _run("UPDATE tasks SET client_visible = TRUE WHERE approval_status <> 'none'")
    _add("tasks", "allow_download", "BOOLEAN NOT NULL DEFAULT TRUE")
    _add("tasks", "from_client", "BOOLEAN NOT NULL DEFAULT FALSE")
    _add("tasks", "due_date", "DATE")
    _add("tasks", "approval_versions", js)
    if _add("stages", "is_approval", "BOOLEAN NOT NULL DEFAULT FALSE"):   # раньше согласование было последним этапом
        _run("UPDATE stages SET is_approval = TRUE WHERE position = "
             "(SELECT MAX(s2.position) FROM stages s2 WHERE s2.project_id = stages.project_id)")
    _add("task_dependencies", "until_stage_id", "INTEGER REFERENCES stages(id) ON DELETE SET NULL")
    role_sql = ("CASE WHEN CAST(u.role AS TEXT) IN ('admin', 'art_director') THEN 'art_director' "
                "WHEN CAST(u.role AS TEXT) = 'client' THEN 'client' ELSE 'artist' END")
    if _add("project_members", "role", "VARCHAR(16) NOT NULL DEFAULT 'artist'"):   # роль в проекте = прежняя глобальная
        _run(f"UPDATE project_members SET role = (SELECT {role_sql} FROM users u WHERE u.id = project_members.user_id)")
    with engine.begin() as conn:   # базы до появления доступа по проектам: добавляем всех во все проекты
        members = conn.execute(text("SELECT COUNT(*) FROM project_members")).scalar()
        projects = conn.execute(text("SELECT COUNT(*) FROM projects")).scalar()
        if members == 0 and projects > 0:
            conn.execute(text("INSERT INTO project_members (project_id, user_id, role) "
                              f"SELECT p.id, u.id, {role_sql} FROM projects p CROSS JOIN users u"))


@app.on_event("startup")
def init_db():
    # MVP: таблицы создаются автоматически. Следующий шаг — миграции через Alembic.
    Base.metadata.create_all(engine)
    migrate()
    try:
        storage.ensure_bucket()
    except Exception as e:  # MinIO может подняться позже
        print(f"[warn] bucket init failed: {e}")


@app.get("/api/health")
def health():
    return {"status": "ok"}
