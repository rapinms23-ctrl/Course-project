import pytest
from sqlalchemy import text

from app.db import engine
from app.main import migrate
from tests.conftest import GLB


# ============ роли по проектам и доступ ============
def test_role_is_per_project(api):
    u, other = api.user("u", "art_director"), api.user("o", "art_director")
    p1, p2 = api.project(u), api.project(other)
    api.join(p2, other, u, "artist")                 # в чужом проекте u — исполнитель
    newbie = api.user("n")
    assert api.c.post(f"/api/projects/{p1}/members", json={"user_id": newbie.id}, headers=u.h).status_code == 201
    assert api.c.post(f"/api/projects/{p2}/members", json={"user_id": newbie.id}, headers=u.h).status_code == 403
    assert api.board(p2, u)["my_role"] == "artist" and api.board(p1, u)["my_role"] == "art_director"
    assert api.c.post(f"/api/projects/{p2}/stages", json={"name": "X"}, headers=u.h).status_code == 403
    assert api.c.post(f"/api/projects/{p1}/stages", json={"name": "X"}, headers=u.h).status_code == 201


def test_project_isolation(api):
    d1, d2, out = api.user("d", "art_director"), api.user("d", "art_director"), api.user("o")
    p1 = api.project(d1)
    t = api.task(p1, d1)
    s = api.stages(p1, d1)
    assert [p["id"] for p in api.c.get("/api/projects", headers=d2.h).json()] == []
    for resp in (api.c.get(f"/api/projects/{p1}/board", headers=d2.h),
                 api.c.patch(f"/api/tasks/{t['id']}", json={"title": "z"}, headers=d2.h),
                 api.c.delete(f"/api/tasks/{t['id']}", headers=d2.h),
                 api.move(t["id"], s[1]["id"], d2),
                 api.c.post(f"/api/tasks/{t['id']}/dependencies", json={"depends_on_id": t["id"]}, headers=d2.h),
                 api.c.get(f"/api/tasks/{t['id']}/assets", headers=d2.h),
                 api.c.patch(f"/api/stages/{s[0]['id']}", json={"wip_limit": 2}, headers=d2.h),
                 api.c.post(f"/api/projects/{p1}/members", json={"user_id": out.id}, headers=d2.h)):
        assert resp.status_code == 404, resp.request.url
    assert api.c.get("/api/users", headers=out.h).status_code == 403
    assert api.c.get("/api/users", headers=d1.h).status_code == 200


def test_members_management(api, team):
    t = api.task(team.pid, team.d, assignee_id=team.a.id)
    assert api.c.get(f"/api/projects/{team.pid}/members", headers=team.c.h).status_code == 403
    assert api.c.get(f"/api/projects/{team.pid}/members", headers=team.a.h).status_code == 200
    r = api.c.post(f"/api/projects/{team.pid}/tasks", json={"title": "x", "assignee_id": team.c.id}, headers=team.d.h)
    assert r.status_code == 422                                     # заказчик не исполнитель
    # смена роли: исполнитель -> заказчик снимает его с задач
    r = api.c.patch(f"/api/projects/{team.pid}/members/{team.a.id}", json={"role": "client"}, headers=team.d.h)
    assert r.status_code == 200 and api.get_task(team.pid, t["id"], team.d)["assignee_id"] is None
    owner = api.board(team.pid, team.d)["project"]["owner_id"]
    assert api.c.patch(f"/api/projects/{team.pid}/members/{owner}", json={"role": "artist"}, headers=team.d.h).status_code == 409
    assert api.c.patch(f"/api/projects/{team.pid}/members/{team.c.id}", json={"role": "admin"}, headers=team.d.h).status_code == 422
    assert api.c.delete(f"/api/projects/{team.pid}/members/{owner}", headers=team.d.h).status_code == 409
    assert api.c.delete(f"/api/projects/{team.pid}/members/{team.c.id}", headers=team.d.h).status_code == 200
    assert api.c.get(f"/api/projects/{team.pid}/board", headers=team.c.h).status_code == 404


# ============ этапы ============
@pytest.mark.parametrize("tpl,names", [("character", 6), ("environment", 6), ("blank", 3)])
def test_templates(api, tpl, names):
    d = api.user("d", "art_director")
    st = api.stages(api.project(d, tpl), d)
    assert len(st) == names and [s["is_approval"] for s in st] == [False] * (names - 1) + [True]


def test_stage_editing(api):
    d = api.user("d", "art_director")
    pid = api.project(d, "blank")
    a, b, appr = api.stages(pid, d)
    # новый этап по умолчанию встаёт перед этапом согласования
    new = api.c.post(f"/api/projects/{pid}/stages", json={"name": " Ревью "}, headers=d.h).json()
    assert [s["name"] for s in api.stages(pid, d)] == ["К работе", "В работе", "Ревью", "Согласование"]
    assert api.c.patch(f"/api/stages/{new['id']}", json={"name": "Контроль", "wip_limit": 2}, headers=d.h).json()["wip_limit"] == 2
    assert api.c.patch(f"/api/stages/{new['id']}", json={"name": "  "}, headers=d.h).status_code == 422
    assert api.c.patch(f"/api/stages/{new['id']}", json={"wip_limit": None}, headers=d.h).json()["wip_limit"] is None
    ids = [s["id"] for s in api.stages(pid, d)]
    r = api.c.post(f"/api/projects/{pid}/stages/reorder", json={"ids": ids[::-1]}, headers=d.h)
    assert r.status_code == 200 and [s["id"] for s in r.json()] == ids[::-1]
    assert api.c.post(f"/api/projects/{pid}/stages/reorder", json={"ids": ids[:-1]}, headers=d.h).status_code == 422
    # удаление: только пустой этап
    t = api.task(pid, d, stage_id=new["id"])
    assert api.c.delete(f"/api/stages/{new['id']}", headers=d.h).status_code == 409
    api.c.delete(f"/api/tasks/{t['id']}", headers=d.h)
    assert api.c.delete(f"/api/stages/{new['id']}", headers=d.h).status_code == 204
    assert [s["position"] for s in api.stages(pid, d)] == [0, 1, 2]
    # единственный этап не удалить
    for s in api.stages(pid, d)[:-1]:
        api.c.delete(f"/api/stages/{s['id']}", headers=d.h)
    last = api.stages(pid, d)[0]
    assert api.c.delete(f"/api/stages/{last['id']}", headers=d.h).status_code == 409


def test_wip_limits(api, team):
    s0, s1 = team.stages[0], team.stages[1]
    assert api.c.patch(f"/api/stages/{s0['id']}", json={"wip_limit": 1}, headers=team.a.h).status_code == 403
    assert api.c.patch(f"/api/stages/{s0['id']}", json={"wip_limit": 0}, headers=team.d.h).status_code == 422
    api.c.patch(f"/api/stages/{s0['id']}", json={"wip_limit": 1}, headers=team.d.h)
    api.task(team.pid, team.d)
    assert api.c.post(f"/api/projects/{team.pid}/tasks", json={"title": "2"}, headers=team.d.h).status_code == 409
    t2 = api.task(team.pid, team.d, stage_id=s1["id"])
    assert api.move(t2["id"], s0["id"], team.d).status_code == 409


def test_card_order(api, team):
    s0, s1 = team.stages[0]["id"], team.stages[1]["id"]
    ids = {n: api.task(team.pid, team.d, title=n)["id"] for n in "ABC"}
    name = {v: k for k, v in ids.items()}
    order = lambda s: "".join(name[t["id"]] for t in api.board(team.pid, team.d)["tasks"] if t["stage_id"] == s)
    assert order(s0) == "ABC"
    api.move(ids["C"], s0, team.d, 0); assert order(s0) == "CAB"
    api.move(ids["A"], s1, team.d, 0); api.move(ids["B"], s1, team.d, 0); assert order(s1) == "BA"
    api.move(ids["C"], s1, team.d, 99); assert order(s1) == "BAC" and order(s0) == ""


# ============ зависимости ============
def test_dependencies_until_stage(api, team):
    s = team.stages
    pred = api.task(team.pid, team.d, title="Модель")
    succ = api.task(team.pid, team.d, title="Текстуры", assignee_id=team.a.id)
    add = lambda **kw: api.c.post(f"/api/tasks/{succ['id']}/dependencies", json={"depends_on_id": pred["id"], **kw}, headers=team.d.h)
    assert api.c.post(f"/api/tasks/{succ['id']}/dependencies", json={"depends_on_id": pred["id"]}, headers=team.a.h).status_code == 403
    assert add(until_stage_id=s[2]["id"]).status_code == 201           # ждать этап «Текстуры»
    assert api.c.post(f"/api/tasks/{pred['id']}/dependencies", json={"depends_on_id": succ["id"]}, headers=team.d.h).status_code == 409
    other = api.user("d", "art_director"); op = api.project(other)
    assert add(until_stage_id=api.stages(op, other)[0]["id"]).status_code == 422
    dep = api.board(team.pid, team.d)["dependencies"]
    assert dep == [{"task_id": succ["id"], "depends_on_id": pred["id"], "until_stage_id": s[2]["id"]}]
    start = lambda who=team.a: api.move(succ["id"], s[1]["id"], who)
    assert start().status_code == 409                                   # модель ещё в «Концепте»
    api.move(pred["id"], s[1]["id"], team.d)
    assert start().status_code == 409                                   # дошла до «Моделинга», надо «Текстуры»
    api.move(pred["id"], s[2]["id"], team.d)
    assert start().status_code == 200                                   # дошла до нужного этапа
    # переопределение директором и upsert этапа
    api.move(succ["id"], s[0]["id"], team.d)
    api.move(pred["id"], s[0]["id"], team.d)
    assert start().status_code == 409 and start(team.d).status_code == 200
    api.move(succ["id"], s[0]["id"], team.d)
    assert add().status_code == 201                                     # без этапа = последний
    assert api.board(team.pid, team.d)["dependencies"][0]["until_stage_id"] is None
    # удаление этапа сбрасывает требование на «последний»
    extra = api.c.post(f"/api/projects/{team.pid}/stages", json={"name": "Доп", "position": 1}, headers=team.d.h).json()
    assert add(until_stage_id=extra["id"]).status_code == 201
    assert api.board(team.pid, team.d)["dependencies"][0]["until_stage_id"] == extra["id"]
    assert api.c.delete(f"/api/stages/{extra['id']}", headers=team.d.h).status_code == 204
    assert api.board(team.pid, team.d)["dependencies"][0]["until_stage_id"] is None


def test_delete_task_with_links_needs_confirm(api, team):
    a, b = api.task(team.pid, team.d), api.task(team.pid, team.d)
    api.c.post(f"/api/tasks/{b['id']}/dependencies", json={"depends_on_id": a["id"]}, headers=team.d.h)
    assert api.c.delete(f"/api/tasks/{a['id']}", headers=team.d.h).status_code == 409
    assert api.c.delete(f"/api/tasks/{a['id']}", params={"confirm": True}, headers=team.d.h).status_code == 204


# ============ видимость для заказчика ============
def test_client_visibility_and_requests(api, team):
    s = team.stages
    hidden = api.task(team.pid, team.d, title="Внутренняя")
    shown = api.task(team.pid, team.d, title="Для заказчика", client_visible=True)
    b = api.board(team.pid, team.c)
    assert b["my_role"] == "client" and len(b["stages"]) == len(s)       # все этапы
    assert [t["title"] for t in b["tasks"]] == ["Для заказчика"] and b["dependencies"] == []
    assert api.c.patch(f"/api/tasks/{hidden['id']}", json={"title": "x"}, headers=team.c.h).status_code == 404   # скрыта совсем
    assert api.c.get(f"/api/tasks/{hidden['id']}/assets", headers=team.c.h).status_code == 404
    assert api.c.patch(f"/api/tasks/{shown['id']}", json={"title": "x"}, headers=team.c.h).status_code == 403    # видна, но править нельзя
    assert api.move(shown["id"], s[1]["id"], team.c).status_code == 403   # двигать нельзя
    # запрос заказчика
    r = api.c.post(f"/api/projects/{team.pid}/tasks", json={"title": "Нужен логотип", "assignee_id": team.a.id,
                                                            "stage_id": s[3]["id"], "client_visible": False}, headers=team.c.h)
    assert r.status_code == 201
    j = r.json()
    assert j["from_client"] and j["client_visible"] and j["assignee_id"] is None and j["stage_id"] == s[0]["id"]
    # исполнитель не может открывать задачи заказчику и назначать
    assert api.c.post(f"/api/projects/{team.pid}/tasks", json={"title": "x", "client_visible": True}, headers=team.a.h).status_code == 403
    mine = api.task(team.pid, team.a, title="Моя")
    assert api.c.patch(f"/api/tasks/{mine['id']}", json={"client_visible": True}, headers=team.a.h).status_code == 403
    assert api.c.patch(f"/api/tasks/{hidden['id']}", json={"client_visible": True}, headers=team.d.h).status_code == 200
    assert len(api.board(team.pid, team.c)["tasks"]) == 3
    api.c.patch(f"/api/tasks/{hidden['id']}", json={"client_visible": False}, headers=team.d.h)
    assert api.c.get(f"/api/tasks/{hidden['id']}/assets", headers=team.c.h).status_code == 404


# ============ модели, версии, скачивание ============
def test_versions_and_download(api, team):
    t = api.task(team.pid, team.d, client_visible=True, assignee_id=team.a.id)
    a = api.upload(t["id"], team.a)
    for i in range(1, 12):
        a = api.upload(t["id"], team.d, a["id"], GLB + bytes([i]))
    vs = a["versions"]
    assert len(vs) == 10 and vs[-1]["version"] == 12                    # хранятся последние 10
    assert api.c.post(f"/api/tasks/{t['id']}/assets", files={"file": ("m.fbx", GLB)}, headers=team.d.h).status_code == 422
    assert api.c.post(f"/api/tasks/{t['id']}/assets", files={"file": ("m.glb", b"nope")}, headers=team.d.h).status_code == 422
    assert api.c.post(f"/api/tasks/{t['id']}/assets", files={"file": ("m.glb", GLB)}, headers=team.c.h).status_code == 403
    old, last = vs[0]["id"], vs[-1]["id"]
    # заказчик видит все версии, но скачивает только последнюю
    assert len(api.c.get(f"/api/tasks/{t['id']}/assets", headers=team.c.h).json()[0]["versions"]) == 10
    assert api.c.get(f"/api/asset-versions/{old}/stream", headers=team.c.h).status_code == 200
    assert api.c.get(f"/api/asset-versions/{old}/download", headers=team.c.h).status_code == 403
    r = api.c.get(f"/api/asset-versions/{last}/download", headers=team.c.h)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and r.content.startswith(b"glTF")
    # выключатель скачивания; сотрудники скачивают любую версию
    api.c.patch(f"/api/tasks/{t['id']}", json={"allow_download": False}, headers=team.d.h)
    assert api.c.get(f"/api/asset-versions/{last}/download", headers=team.c.h).status_code == 403
    assert api.c.get(f"/api/asset-versions/{old}/download", headers=team.a.h).status_code == 200
    assert api.c.patch(f"/api/tasks/{t['id']}", json={"allow_download": True}, headers=team.a.h).status_code == 403
    # посторонний ничего не видит
    out = api.user("o")
    assert api.c.get(f"/api/asset-versions/{last}/stream", headers=out.h).status_code == 404
    assert api.c.get(f"/api/asset-versions/{last}/download", headers=out.h).status_code == 404


# ============ согласование ============
def test_approval_flow(api, team):
    s = team.stages
    appr = s[-1]["id"]
    t = api.task(team.pid, team.d, client_visible=True, assignee_id=team.a.id)
    internal = api.task(team.pid, team.d, assignee_id=team.a.id)
    a = api.upload(t["id"], team.a)
    v1 = a["versions"][-1]["id"]
    dec = lambda who, d, comment="", versions=None: api.c.post(
        f"/api/tasks/{t['id']}/approval", json={"decision": d, "comment": comment, "versions": [v1] if versions is None else versions}, headers=who.h)
    state = lambda: api.get_task(team.pid, t["id"], team.d)["approval_status"]
    assert state() == "none" and dec(team.c, "approve").status_code == 409
    # внутренняя задача проходит согласование без заказчика
    api.move(internal["id"], appr, team.d)
    assert api.get_task(team.pid, internal["id"], team.d)["approval_status"] == "none"
    # передача на согласование
    assert api.move(t["id"], appr, team.a).status_code == 200 and state() == "pending"
    assert dec(team.a, "approve").status_code == 403 and dec(team.d, "approve").status_code == 403
    # решение привязано к версии: за время просмотра загрузили новую
    api.upload(t["id"], team.a, a["id"], GLB + b"1")
    r = dec(team.c, "approve")
    assert r.status_code == 409 and "новая версия" in r.json()["detail"]
    v2 = api.c.get(f"/api/tasks/{t['id']}/assets", headers=team.c.h).json()[0]["versions"][-1]["id"]
    r = dec(team.c, "approve", versions=[v2])
    assert r.status_code == 200 and r.json()["approval_versions"] == [v2] and r.json()["approval_status"] == "approved"
    assert dec(team.c, "approve", versions=[v2]).status_code == 409
    # вынесли и вернули: статус сбрасывается, затем снова ждёт решения
    api.move(t["id"], s[1]["id"], team.d)
    assert state() == "none"
    api.move(t["id"], appr, team.d)
    assert state() == "pending"
    # замечание: комментарий обязателен, задача остаётся в этапе согласования
    assert dec(team.c, "changes", "  ", versions=[v2]).status_code == 422
    r = dec(team.c, "changes", "Нос слишком длинный", versions=[v2])
    assert r.json()["approval_status"] == "changes" and r.json()["stage_id"] == appr
    # арт-директор выбирает этап возврата
    rw = lambda who, st: api.c.post(f"/api/tasks/{t['id']}/rework", json={"stage_id": st}, headers=who.h)
    assert rw(team.a, s[1]["id"]).status_code == 403 and rw(team.c, s[1]["id"]).status_code == 403
    assert rw(team.d, appr).status_code == 422 and rw(team.d, 99999).status_code == 422
    r = rw(team.d, s[1]["id"])
    assert r.status_code == 200 and r.json()["stage_id"] == s[1]["id"] and r.json()["approval_status"] == "changes"
    assert rw(team.d, s[1]["id"]).status_code == 409
    api.move(t["id"], appr, team.a)
    j = api.get_task(team.pid, t["id"], team.d)
    assert j["approval_status"] == "pending" and j["approval_comment"] == ""
    assert dec(api.admin, "approve", versions=[v2]).status_code == 200      # админ тоже может


def test_changes_request_blocks_dependents(api, team):
    s = team.stages
    appr = s[-1]["id"]
    pred = api.task(team.pid, team.d, client_visible=True)
    succ = api.task(team.pid, team.d, assignee_id=team.a.id)
    api.c.post(f"/api/tasks/{succ['id']}/dependencies", json={"depends_on_id": pred["id"]}, headers=team.d.h)
    api.move(pred["id"], appr, team.d)
    assert api.move(succ["id"], s[1]["id"], team.a).status_code == 200      # дошла до последнего этапа = завершена
    api.move(succ["id"], s[0]["id"], team.d)
    api.c.post(f"/api/tasks/{pred['id']}/approval", json={"decision": "changes", "comment": "переделать"}, headers=team.c.h)
    assert api.move(succ["id"], s[1]["id"], team.a).status_code == 409      # замечание заказчика: не завершена


def test_approval_stage_switch(api):
    d, cl = api.user("d", "art_director"), api.user("c")
    pid = api.project(d, "blank")
    api.join(pid, d, cl, "client")
    a, b, appr = api.stages(pid, d)
    t = api.task(pid, d, stage_id=b["id"], client_visible=True)
    assert api.get_task(pid, t["id"], d)["approval_status"] == "none"
    api.c.patch(f"/api/stages/{b['id']}", json={"is_approval": True}, headers=d.h)      # этап согласования переехал
    st = api.stages(pid, d)
    assert [x["is_approval"] for x in st] == [False, True, False]
    assert api.get_task(pid, t["id"], d)["approval_status"] == "pending"
    api.c.patch(f"/api/tasks/{t['id']}", json={"client_visible": False}, headers=d.h)
    assert api.get_task(pid, t["id"], d)["approval_status"] == "none"


# ============ метки и ответы ============
def test_pins_and_replies(api, team):
    t = api.task(team.pid, team.d, client_visible=True, assignee_id=team.a.id)
    vid = api.upload(t["id"], team.a)["versions"][0]["id"]
    pin = lambda who, **kw: api.c.post(f"/api/asset-versions/{vid}/pins", json={"x": 1, "y": 2, "z": 3, "text": "Поправить", **kw}, headers=who.h)
    r = pin(team.c, nx=0, ny=1, nz=0)
    assert r.status_code == 201 and r.json()["ny"] == 1 and r.json()["replies"] == []
    pid_ = r.json()["id"]
    assert pin(team.a).status_code == 403                                # исполнитель меток не ставит
    assert pin(team.d).status_code == 201
    assert pin(team.c).status_code == 201 and len(api.c.get(f"/api/asset-versions/{vid}/pins", headers=team.a.h).json()) == 3
    # ответы: исполнитель, арт-директор и заказчик
    for who, txt in ((team.a, "Сделаю"), (team.c, "Спасибо"), (team.d, "Принято")):
        r = api.c.post(f"/api/pins/{pid_}/replies", json={"text": txt}, headers=who.h)
        assert r.status_code == 201
    replies = api.c.get(f"/api/asset-versions/{vid}/pins", headers=team.d.h).json()[0]["replies"]
    assert [x["text"] for x in replies] == ["Сделаю", "Спасибо", "Принято"]
    assert api.c.post(f"/api/pins/{pid_}/replies", json={"text": ""}, headers=team.a.h).status_code == 422
    # закрывают исполнитель и арт-директор, заказчик нет
    assert api.c.patch(f"/api/pins/{pid_}/resolve", headers=team.c.h).status_code == 403
    assert api.c.patch(f"/api/pins/{pid_}/resolve", headers=team.a.h).json()["resolved"] is True
    # лимит меток и посторонние
    for _ in range(17):
        assert pin(team.d).status_code == 201
    assert pin(team.d).status_code == 409
    out = api.user("o")
    assert api.c.post(f"/api/pins/{pid_}/replies", json={"text": "x"}, headers=out.h).status_code == 404
    api.c.patch(f"/api/tasks/{t['id']}", json={"client_visible": False}, headers=team.d.h)
    assert api.c.post(f"/api/pins/{pid_}/replies", json={"text": "x"}, headers=team.c.h).status_code == 404


# ============ миграция старой базы ============
def test_migration_from_old_schema(api):
    d, cl = api.user("d", "art_director"), api.user("c", "client")
    pid = api.project(d)
    api.join(pid, d, cl, "client")
    last = api.stages(pid, d)[-1]
    t = api.task(pid, d, stage_id=last["id"], client_visible=True)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE stages DROP COLUMN is_approval"))
        conn.execute(text("ALTER TABLE project_members DROP COLUMN role"))
        conn.execute(text("ALTER TABLE tasks DROP COLUMN client_visible"))
        conn.execute(text("ALTER TABLE tasks DROP COLUMN approval_versions"))
        conn.execute(text("ALTER TABLE tasks DROP COLUMN due_date"))
    migrate()
    st = api.stages(pid, d)
    assert [s["is_approval"] for s in st] == [False] * 5 + [True]
    assert api.board(pid, cl)["my_role"] == "client"                   # роль в проекте взята из прежней глобальной
    assert api.board(pid, d)["my_role"] == "art_director"
    j = api.get_task(pid, t["id"], d)
    assert j["client_visible"] is True and j["approval_status"] == "pending" and j["approval_versions"] == []
    assert "due_date" in j and j["due_date"] is None


# ============ редактирование и удаление задач ============
def test_task_editing(api, team):
    t = api.task(team.pid, team.d, title="Старое", assignee_id=team.a.id)
    mine = api.task(team.pid, team.a, title="Моя")
    other = api.task(team.pid, team.d, title="Чужая")
    patch = lambda who, tid, **kw: api.c.patch(f"/api/tasks/{tid}", json=kw, headers=who.h)
    r = patch(team.d, t["id"], title=" Новое ", description="Описание", story_points=5, due_date="2026-12-01")
    j = r.json()
    assert r.status_code == 200 and j["title"] == "Новое" and j["due_date"] == "2026-12-01" and j["story_points"] == 5
    assert patch(team.a, t["id"], story_points=8, due_date=None).json()["due_date"] is None   # назначена исполнителю
    assert patch(team.a, mine["id"], description="x").status_code == 200                       # создал сам
    assert patch(team.a, other["id"], title="x").status_code == 403                            # чужая
    for bad in ({"title": "  "}, {"story_points": 101}, {"story_points": -1}, {"due_date": "не дата"}):
        assert patch(team.d, t["id"], **bad).status_code == 422, bad
    assert patch(team.d, t["id"], description=None).json()["description"] == ""
    assert patch(team.d, t["id"], story_points=None).json()["story_points"] is None
    visible = api.task(team.pid, team.d, client_visible=True)
    assert patch(team.c, visible["id"], title="x").status_code == 403


def test_delete_task_removes_files(api, team):
    from app import storage
    from app.db import SessionLocal
    from app.models import AssetVersion
    t = api.task(team.pid, team.d)
    a = api.upload(t["id"], team.d)
    api.upload(t["id"], team.d, a["id"], GLB + b"1")
    with SessionLocal() as db:
        keys = [v.s3_key for v in db.query(AssetVersion).filter(AssetVersion.asset_id == a["id"])]
    assert len(keys) == 2 and all(storage._local(k).exists() for k in keys)
    assert api.c.delete(f"/api/tasks/{t['id']}", headers=team.a.h).status_code == 403
    assert api.c.delete(f"/api/tasks/{t['id']}", headers=team.d.h).status_code == 204
    assert not any(storage._local(k).exists() for k in keys)
    assert api.c.get(f"/api/tasks/{t['id']}/assets", headers=team.d.h).status_code == 404


# ============ уведомления ============
def _notes(api, who, **params):
    return api.c.get("/api/notifications", params=params, headers=who.h).json()


def _texts(api, who):
    return [n["text"] for n in _notes(api, who)]


def _unread(api, who):
    return api.c.get("/api/notifications/unread-count", headers=who.h).json()["count"]


def test_notifications_flow(api, team):
    d, a, c, pid, s = team.d, team.a, team.c, team.pid, team.stages
    appr = s[-1]["id"]
    read_all = lambda who: api.c.post("/api/notifications/read", json={"all": True}, headers=who.h)
    # добавление в проект
    assert any("Вас добавили в проект" in x for x in _texts(api, a)) and any("заказчик" in x for x in _texts(api, c))
    read_all(a); read_all(c)
    assert _unread(api, a) == 0 and _unread(api, d) == 0
    # назначение: автору действия ничего не приходит
    t = api.task(pid, d, title="Модель", assignee_id=a.id, client_visible=True)
    assert _texts(api, a)[0] == "Вам назначена задача «Модель»" and _unread(api, d) == 0 and _unread(api, c) == 0
    # сдача на согласование -> заказчику
    api.move(t["id"], appr, a)
    assert _texts(api, c)[0] == "«Модель» ждёт вашего решения"
    # замечание -> арт-директору и исполнителю
    r = api.c.post(f"/api/tasks/{t['id']}/approval", json={"decision": "changes", "comment": "Нос длинный", "versions": []}, headers=c.h)
    assert r.status_code == 200
    assert "просит доработку" in _texts(api, d)[0] and "Нос длинный" in _texts(api, a)[0]
    # возврат на доработку -> исполнителю и заказчику
    api.c.post(f"/api/tasks/{t['id']}/rework", json={"stage_id": s[1]["id"]}, headers=d.h)
    assert "возвращена на доработку" in _texts(api, a)[0] and "принято" in _texts(api, c)[0]
    # метка заказчика и ответ на неё
    asset = api.upload(t["id"], d)
    vid = asset["versions"][0]["id"]
    api.c.post(f"/api/asset-versions/{vid}/pins", json={"x": 0, "y": 0, "z": 0, "text": "Цвет"}, headers=c.h)
    assert "оставил метку" in _texts(api, d)[0] and "оставил метку" in _texts(api, a)[0]
    pin_id = api.c.get(f"/api/asset-versions/{vid}/pins", headers=d.h).json()[0]["id"]
    api.c.post(f"/api/pins/{pin_id}/replies", json={"text": "Исправим"}, headers=a.h)
    assert "Ответ на метку" in _texts(api, c)[0]
    # новая версия, пока задача ждёт решения -> заказчику
    api.move(t["id"], appr, a)
    api.upload(t["id"], d, asset["id"], GLB + b"1")
    assert "новая версия" in _texts(api, c)[0]
    # скрытые от заказчика задачи его не касаются
    hidden = api.task(pid, d, title="Скрытая", assignee_id=a.id)
    before = _unread(api, c)
    api.move(hidden["id"], appr, a)
    assert _unread(api, c) == before
    # разблокировка зависимой задачи: один раз, у исполнителя
    pred = api.task(pid, d, title="Блок")
    succ = api.task(pid, d, title="Зависимая", assignee_id=a.id)
    api.c.post(f"/api/tasks/{succ['id']}/dependencies", json={"depends_on_id": pred["id"], "until_stage_id": s[1]["id"]}, headers=d.h)
    n = _unread(api, a)
    api.move(pred["id"], s[1]["id"], d)
    assert _unread(api, a) == n + 1 and "разблокирована" in _texts(api, a)[0]
    api.move(pred["id"], s[2]["id"], d)
    assert _unread(api, a) == n + 1
    # участие и роль
    new = api.user("n")
    api.join(pid, d, new, "artist")
    assert "Вас добавили в проект" in _texts(api, new)[0]
    api.c.patch(f"/api/projects/{pid}/members/{new.id}", json={"role": "client"}, headers=d.h)
    assert "роль" in _texts(api, new)[0].lower()
    # прочитано: только свои
    items = _notes(api, a, unread=True)
    assert items and all(not x["read"] for x in items) and items[0]["project_name"] == "P"
    first = items[0]["id"]
    assert api.c.post("/api/notifications/read", json={"ids": [first]}, headers=c.h).json()["marked"] == 0
    assert api.c.post("/api/notifications/read", json={"ids": [first]}, headers=a.h).json()["marked"] == 1
    assert read_all(a).json()["marked"] >= 1 and _unread(api, a) == 0
    # удаление задачи убирает её уведомления
    assert api.c.delete(f"/api/tasks/{t['id']}", params={"confirm": True}, headers=d.h).status_code == 204
    assert not any(x["task_id"] == t["id"] for x in _notes(api, a) + _notes(api, c))


# ============ аналитика (права и форма ответа) ============
def test_analytics_endpoint(api, team):
    d, a, c, pid, s = team.d, team.a, team.c, team.pid, team.stages
    late = api.task(pid, d, title="Старая", assignee_id=a.id)
    api.c.patch(f"/api/tasks/{late['id']}", json={"due_date": "2020-01-01", "story_points": 3}, headers=d.h)
    api.task(pid, d, title="Без исполнителя")
    done = api.task(pid, d, title="Готова")
    api.move(done["id"], s[1]["id"], d)
    api.move(done["id"], s[-1]["id"], d)
    r = api.c.get(f"/api/projects/{pid}/analytics", headers=d.h)
    assert r.status_code == 200
    j = r.json()
    assert j["summary"]["total"] == 3 and j["summary"]["done"] == 1 and j["summary"]["overdue"] == 1
    assert j["summary"]["unassigned"] == 1 and len(j["stages"]) == len(s) and len(j["throughput"]) == 8
    assert [w["name"] for w in j["workload"] if w["user_id"] == a.id] == [a_name(api, a, pid, d)]
    assert j["overdue"][0]["title"] == "Старая" and j["cycle"]["samples"] == 1
    for who in (a, c):
        assert api.c.get(f"/api/projects/{pid}/analytics", headers=who.h).status_code == 403
    assert api.c.get(f"/api/projects/{pid}/analytics", headers=api.user("o").h).status_code == 404
    assert api.c.get(f"/api/projects/{pid}/analytics", headers=api.admin.h).status_code == 200


def a_name(api, user, pid, manager):
    return next(m["name"] for m in api.c.get(f"/api/projects/{pid}/members", headers=manager.h).json() if m["id"] == user.id)
