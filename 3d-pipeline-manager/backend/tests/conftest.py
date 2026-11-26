import os
import tempfile
from dataclasses import dataclass

import pytest

# окружение должно быть выставлено до импорта приложения
_tmp = tempfile.mkdtemp()
os.environ.update(DATABASE_URL=f"sqlite:///{_tmp}/test.db", STORAGE_BACKEND="local",
                  LOCAL_PATH=f"{_tmp}/files", SECRET_KEY="test")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

GLB = b"glTF" + b"\0" * 64


@dataclass
class U:
    id: int
    h: dict


class Api:
    def __init__(self, c: TestClient):
        self.c, self.n = c, 0
        self.admin = self.reg("admin")   # первый зарегистрированный пользователь = администратор

    def reg(self, name: str) -> U:
        self.n += 1
        j = self.c.post("/api/auth/register", json={"email": f"{name}{self.n}@t.io", "name": f"{name}{self.n}",
                                                    "password": "secret1"}).json()
        return U(j["user"]["id"], {"Authorization": "Bearer " + j["access_token"]})

    def user(self, name="u", global_role=None) -> U:
        u = self.reg(name)
        if global_role:
            assert self.c.patch(f"/api/users/{u.id}/role", json={"role": global_role}, headers=self.admin.h).status_code == 200
        return u

    def project(self, owner: U, template="character") -> int:
        r = self.c.post("/api/projects", json={"name": "P", "template": template}, headers=owner.h)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def join(self, pid: int, manager: U, user: U, role: str):
        r = self.c.post(f"/api/projects/{pid}/members", json={"user_id": user.id, "role": role}, headers=manager.h)
        assert r.status_code == 201, r.text

    def board(self, pid: int, who: U) -> dict:
        r = self.c.get(f"/api/projects/{pid}/board", headers=who.h)
        assert r.status_code == 200, r.text
        return r.json()

    def stages(self, pid: int, who: U) -> list:
        return self.board(pid, who)["stages"]

    def task(self, pid: int, who: U, **body) -> dict:
        body.setdefault("title", "T")
        r = self.c.post(f"/api/projects/{pid}/tasks", json=body, headers=who.h)
        assert r.status_code == 201, r.text
        return r.json()

    def move(self, tid: int, stage_id: int, who: U, index=0):
        return self.c.post(f"/api/tasks/{tid}/move", json={"stage_id": stage_id, "index": index}, headers=who.h)

    def upload(self, tid: int, who: U, asset_id=None, data=GLB):
        r = self.c.post(f"/api/tasks/{tid}/assets", files={"file": ("m.glb", data)},
                        data={"asset_id": asset_id} if asset_id else {}, headers=who.h)
        assert r.status_code == 201, r.text
        return r.json()

    def get_task(self, pid: int, tid: int, who: U) -> dict:
        return next(t for t in self.board(pid, who)["tasks"] if t["id"] == tid)


@pytest.fixture(scope="session")
def api():
    with TestClient(app) as c:
        yield Api(c)


@pytest.fixture()
def team(api):
    """Проект с арт-директором, исполнителем и заказчиком."""
    d, a, cl = api.user("dir", "art_director"), api.user("art"), api.user("cli")
    pid = api.project(d)
    api.join(pid, d, a, "artist")
    api.join(pid, d, cl, "client")
    return type("Team", (), dict(d=d, a=a, c=cl, pid=pid, stages=api.stages(pid, d)))
