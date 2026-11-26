from datetime import date, datetime

from app.analytics import build

D = lambda d, h=0: datetime(2026, 11, d, h)
STAGES = [{"id": 1, "name": "Todo", "position": 0, "wip_limit": None, "is_approval": False},
          {"id": 2, "name": "Work", "position": 1, "wip_limit": 2, "is_approval": False},
          {"id": 3, "name": "Review", "position": 2, "wip_limit": None, "is_approval": False},
          {"id": 4, "name": "Done", "position": 3, "wip_limit": None, "is_approval": True}]
NOW = D(20, 12)   # пятница


def task(i, stage, created, assignee=None, points=None, due=None, status="none"):
    return {"id": i, "title": f"T{i}", "stage_id": stage, "assignee_id": assignee, "story_points": points,
            "due_date": due, "created_at": created, "approval_status": status}


def ev(task_id, action, at, **payload):
    return {"task_id": task_id, "action": action, "at": at, "payload": payload}


def scenario():
    tasks = [task(1, 4, D(1), 7, 3, None, "approved"),
             task(2, 2, D(5), 7, 5, date(2026, 11, 10)),
             task(3, 1, D(2)),
             task(4, 2, D(1), 7, 3)]
    events = sorted([
        ev(1, "task.create", D(1), stage_id=1), ev(1, "task.move", D(3), from_stage=1, to_stage=2),
        ev(1, "task.move", D(8), from_stage=2, to_stage=4), ev(1, "approval.approve", D(10)),
        ev(2, "task.create", D(5), stage_id=1), ev(2, "task.move", D(6), from_stage=1, to_stage=2),
        ev(2, "approval.changes", D(12)),
        ev(3, "task.create", D(2), stage_id=1),
        ev(4, "task.create", D(1), stage_id=1), ev(4, "task.move", D(4), from_stage=1, to_stage=2),
        ev(4, "task.move", D(6), from_stage=2, to_stage=1), ev(4, "task.move", D(7), from_stage=1, to_stage=2),
    ], key=lambda e: e["at"])
    return build(STAGES, tasks, events, {7: "Артём"}, NOW)


def test_summary_and_workload():
    r = scenario()
    assert r["summary"] == {"total": 4, "done": 1, "in_progress": 3, "overdue": 1, "awaiting_client": 0,
                            "changes_requested": 0, "unassigned": 1}
    work = {w["user_id"]: w for w in r["workload"]}
    assert work[7] == {"user_id": 7, "name": "Артём", "open": 2, "points": 8, "overdue": 1}
    assert work[None]["name"] == "Без исполнителя" and work[None]["open"] == 1
    assert r["overdue"] == [{"id": 2, "title": "T2", "due_date": "2026-11-10", "days_late": 10, "assignee_id": 7, "assignee": "Артём"}]


def test_time_in_stages_and_bottleneck():
    r = scenario()
    st = {s["id"]: s for s in r["stages"]}
    assert (st[1]["avg_days"], st[1]["samples"]) == (1.75, 4)         # 2, 1, 3, 1 дней
    assert (st[2]["avg_days"], st[2]["samples"]) == (3.5, 2)          # 5 и 2 дня
    assert st[2]["current_age_days"] == 14.0 and st[1]["current_age_days"] == 18.5
    assert [st[i]["wip"] for i in (1, 2, 3, 4)] == [1, 2, 0, 1]
    assert st[4]["is_last"] and st[4]["avg_days"] is None
    assert r["bottleneck_stage_id"] == 2


def test_cycle_throughput_and_approval():
    r = scenario()
    assert r["cycle"] == {"avg_days": 7.0, "median_days": 7.0, "samples": 1}
    assert len(r["throughput"]) == 8 and sum(w["done"] for w in r["throughput"]) == 1
    assert r["throughput"][-3] == {"start": "2026-11-02", "done": 1}
    assert r["approval"] == {"avg_wait_days": 2.0, "approved": 1, "changes": 1, "changes_share": 0.5}


def test_empty_project():
    r = build(STAGES, [], [], {}, NOW)
    assert r["summary"]["total"] == 0 and r["cycle"]["avg_days"] is None and r["bottleneck_stage_id"] is None
    assert r["workload"] == [] and r["approval"]["changes_share"] is None


def test_task_without_log_falls_back_to_current_stage():
    r = build(STAGES, [task(1, 2, D(10))], [], {}, NOW)   # событий нет: считаем, что задача стоит в этапе с момента создания
    st = {s["id"]: s for s in r["stages"]}
    assert st[2]["current_age_days"] == 10.5 and r["bottleneck_stage_id"] == 2


def test_short_durations_are_not_a_bottleneck():
    # всё происходит в пределах часа: сравнивать нечего, ярлык «узкое место» не нужен
    t = [task(1, 2, D(20, 10)), task(2, 2, D(20, 10))]
    events = [x for i in (1, 2) for x in (ev(i, "task.create", D(20, 10), stage_id=1), ev(i, "task.move", D(20, 11), from_stage=1, to_stage=2))]
    r = build(STAGES, t, events, {}, D(20, 12))
    st = {s["id"]: s for s in r["stages"]}
    assert st[1]["avg_days"] == 0.04 and r["bottleneck_stage_id"] is None
