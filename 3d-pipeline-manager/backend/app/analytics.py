"""Аналитика проекта: считается по задачам и журналу действий. Чистые функции без обращения к базе."""
from datetime import date, datetime, timedelta
from statistics import mean, median

DAY = 86400.0
MIN_BOTTLENECK_DAYS = 0.5
STAGE_ACTIONS = ("task.create", "task.update", "task.move", "task.rework")
DECISIONS = ("approval.approve", "approval.changes")


def _days(a: datetime, b: datetime) -> float:
    return max(0.0, (b - a).total_seconds() / DAY)


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


def _timeline(task: dict, events: list[dict], first_stage: int) -> list[tuple[int, datetime]]:
    """Где и с какого момента находилась задача: [(этап, когда вошла), ...]."""
    initial = None
    for e in events:
        if e["action"] == "task.create" and e["payload"].get("stage_id"):
            initial = e["payload"]["stage_id"]
            break
        if e["action"] == "task.move" and e["payload"].get("from_stage"):
            initial = e["payload"]["from_stage"]
            break
    tl = [(initial if initial is not None else first_stage, task["created_at"])]
    for e in events:
        stage = None
        if e["action"] in ("task.create", "task.update"):
            stage = e["payload"].get("stage_id")
        elif e["action"] in ("task.move", "task.rework"):
            stage = e["payload"].get("to_stage")
        if stage is None or stage == tl[-1][0]:
            continue
        tl.append((stage, e["at"]))
    if tl[-1][0] != task["stage_id"]:   # переход, который не попал в журнал
        tl.append((task["stage_id"], events[-1]["at"] if events else task["created_at"]))
    return tl


def build(stages: list[dict], tasks: list[dict], events: list[dict], names: dict[int, str],
          now: datetime, weeks: int = 8) -> dict:
    stages = sorted(stages, key=lambda s: s["position"])
    first_id, last_id = stages[0]["id"], stages[-1]["id"]
    appr_id = next((s["id"] for s in stages if s["is_approval"]), None)
    today = now.date()
    by_task: dict[int, list[dict]] = {}
    for e in events:
        by_task.setdefault(e["task_id"], []).append(e)

    wip = {s["id"]: 0 for s in stages}
    samples = {s["id"]: [] for s in stages}     # сколько дней задачи проводили в этапе (завершённые отрезки)
    ages = {s["id"]: [] for s in stages}        # сколько дней задачи стоят в этапе сейчас
    cycle, done_dates, waits = [], [], []
    approved = changes = 0
    load: dict[int | None, dict] = {}
    overdue = []
    done_count = pending = changes_open = unassigned = 0

    for t in tasks:
        evs = by_task.get(t["id"], [])
        tl = _timeline(t, evs, first_id)
        done = t["stage_id"] == last_id and t["approval_status"] != "changes"
        if t["stage_id"] in wip:
            wip[t["stage_id"]] += 1
        for (sid, a), (_, b) in zip(tl, tl[1:]):
            if sid in samples and sid != last_id:
                samples[sid].append(_days(a, b))
        sid, since = tl[-1]
        if sid in ages and sid != last_id:
            ages[sid].append(_days(since, now))

        if done:
            done_count += 1
            completion = next((at for s, at in reversed(tl) if s == last_id), t["created_at"])
            cycle.append(_days(t["created_at"], completion))
            done_dates.append(completion.date())
        else:
            rec = load.setdefault(t["assignee_id"], {"open": 0, "points": 0, "overdue": 0})
            rec["open"] += 1
            rec["points"] += t["story_points"] or 0
            if t["assignee_id"] is None:
                unassigned += 1
            if t["due_date"] and t["due_date"] < today:
                rec["overdue"] += 1
                overdue.append({"id": t["id"], "title": t["title"], "due_date": t["due_date"].isoformat(),
                                "days_late": (today - t["due_date"]).days, "assignee_id": t["assignee_id"],
                                "assignee": names.get(t["assignee_id"]) if t["assignee_id"] else None})
        if t["approval_status"] == "pending":
            pending += 1
        elif t["approval_status"] == "changes":
            changes_open += 1

        for e in evs:   # решения заказчика и сколько он их ждал
            if e["action"] not in DECISIONS:
                continue
            approved += e["action"] == "approval.approve"
            changes += e["action"] == "approval.changes"
            if appr_id is not None:
                entered = [at for s, at in tl if s == appr_id and at <= e["at"]]
                if entered:
                    waits.append(_days(entered[-1], e["at"]))

    # узкое место: этап, где задачи проводят больше всего времени (но не меньше полусуток, иначе это шум)
    bottleneck = None
    cand = [s["id"] for s in stages if s["id"] != last_id and len(samples[s["id"]]) >= 2]
    if cand:
        bottleneck = max(cand, key=lambda i: mean(samples[i]))
        if mean(samples[bottleneck]) < MIN_BOTTLENECK_DAYS:
            bottleneck = None
    if bottleneck is None:
        cand = [s["id"] for s in stages if s["id"] != last_id and ages[s["id"]]]
        if cand:
            bottleneck = max(cand, key=lambda i: mean(ages[i]))
            if mean(ages[bottleneck]) < MIN_BOTTLENECK_DAYS:
                bottleneck = None

    monday = today - timedelta(days=today.weekday())
    throughput = []
    for i in range(weeks - 1, -1, -1):
        start = monday - timedelta(days=7 * i)
        throughput.append({"start": start.isoformat(),
                           "done": sum(1 for d in done_dates if start <= d <= start + timedelta(days=6))})

    total = len(tasks)
    approvals = approved + changes
    return {
        "summary": {"total": total, "done": done_count, "in_progress": total - done_count, "overdue": len(overdue),
                    "awaiting_client": pending, "changes_requested": changes_open, "unassigned": unassigned},
        "stages": [{"id": s["id"], "name": s["name"], "wip": wip[s["id"]], "wip_limit": s["wip_limit"],
                    "avg_days": _r(mean(samples[s["id"]])) if samples[s["id"]] else None,
                    "samples": len(samples[s["id"]]),
                    "current_age_days": _r(mean(ages[s["id"]])) if ages[s["id"]] else None,
                    "is_last": s["id"] == last_id} for s in stages],
        "bottleneck_stage_id": bottleneck,
        "workload": sorted(
            [{"user_id": uid, "name": names.get(uid, "?") if uid else "Без исполнителя", **rec}
             for uid, rec in load.items()], key=lambda r: (-r["open"], r["name"])),
        "cycle": {"avg_days": _r(mean(cycle)) if cycle else None, "median_days": _r(median(cycle)) if cycle else None,
                  "samples": len(cycle)},
        "throughput": throughput,
        "approval": {"avg_wait_days": _r(mean(waits)) if waits else None, "approved": approved, "changes": changes,
                     "changes_share": round(changes / approvals, 2) if approvals else None},
        "overdue": sorted(overdue, key=lambda o: -o["days_late"])[:10],
    }
