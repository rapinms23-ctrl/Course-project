from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import Role


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=6, max_length=128)


class UserOut(ORM):
    id: int
    email: str
    name: str
    role: Role


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class RoleIn(BaseModel):
    role: Role


class MemberOut(BaseModel):
    id: int
    email: str
    name: str
    role: Role          # роль в проекте
    global_role: Role   # роль в системе


class MemberIn(BaseModel):
    user_id: int
    role: Role | None = None


class MemberRoleIn(BaseModel):
    role: Role


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    template: Literal["character", "environment", "blank"] = "character"


class StageOut(ORM):
    id: int
    name: str
    position: int
    wip_limit: int | None
    is_approval: bool


class StageIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    is_approval: bool = False
    wip_limit: int | None = Field(default=None, ge=1, le=99)
    position: int | None = Field(default=None, ge=0)


class StagePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    wip_limit: int | None = Field(default=None, ge=1, le=99)  # null = без лимита
    is_approval: bool | None = None


class ReorderIn(BaseModel):
    ids: list[int]


class ProjectOut(ORM):
    id: int
    owner_id: int
    name: str
    description: str


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=10000)
    stage_id: int | None = None
    assignee_id: int | None = None
    story_points: int | None = Field(default=None, ge=0, le=100)
    due_date: date | None = None
    attrs: dict = {}
    client_visible: bool = False


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    stage_id: int | None = None
    assignee_id: int | None = None
    story_points: int | None = Field(default=None, ge=0, le=100)   # null = без оценки
    due_date: date | None = None                                    # null = без срока
    attrs: dict | None = None
    client_visible: bool | None = None
    allow_download: bool | None = None


class TaskOut(ORM):
    id: int
    project_id: int
    stage_id: int
    title: str
    description: str
    assignee_id: int | None
    creator_id: int
    story_points: int | None
    attrs: dict
    due_date: date | None = None
    client_visible: bool = False
    allow_download: bool = True
    from_client: bool = False
    approval_status: str = "none"
    approval_comment: str = ""
    approval_at: datetime | None = None
    approval_versions: list[int] = []


class MoveIn(BaseModel):
    stage_id: int
    index: int = Field(ge=0)  # место в итоговом списке колонки (с нуля)


class DependencyIn(BaseModel):
    depends_on_id: int
    until_stage_id: int | None = None  # пусто = ждать последнего этапа


class DependencyOut(ORM):
    task_id: int
    depends_on_id: int
    until_stage_id: int | None = None


class BoardOut(BaseModel):
    project: ProjectOut
    stages: list[StageOut]
    tasks: list[TaskOut]
    dependencies: list[DependencyOut] = []
    my_role: Role


class NotificationOut(BaseModel):
    id: int
    kind: str
    text: str
    project_id: int | None
    project_name: str | None
    task_id: int | None
    created_at: datetime
    read: bool


class ReadIn(BaseModel):
    ids: list[int] = []
    all: bool = False


class DecisionIn(BaseModel):
    decision: Literal["approve", "changes"]
    comment: str = Field(default="", max_length=2000)
    versions: list[int] = []   # последние версии моделей, которые видел заказчик


class ReworkIn(BaseModel):
    stage_id: int


class AssetVersionOut(ORM):
    id: int
    version: int
    size_bytes: int
    sha256: str


class AssetOut(ORM):
    id: int
    name: str
    versions: list[AssetVersionOut]


class PinIn(BaseModel):
    x: float
    y: float
    z: float
    nx: float | None = None
    ny: float | None = None
    nz: float | None = None
    text: str = Field(min_length=1, max_length=2000)


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ReplyOut(BaseModel):
    id: int
    author_name: str
    text: str
    created_at: datetime


class PinOut(BaseModel):
    id: int
    author_id: int
    author_name: str
    x: float
    y: float
    z: float
    nx: float | None = None
    ny: float | None = None
    nz: float | None = None
    text: str
    resolved: bool
    replies: list[ReplyOut] = []
