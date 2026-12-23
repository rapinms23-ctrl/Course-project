import { useEffect, useState } from "react";
import { AnalyticsData, api } from "./api";

const fmtDays = (d: number | null) => (d == null ? "—" : d * 24 < 1 ? "меньше часа" : d < 1 ? `${Math.round(d * 24)} ч` : `${d.toFixed(1)} дн.`);
const width = (v: number, max: number) => `${max > 0 && v > 0 ? Math.max(3, Math.round((v / max) * 100)) : 0}%`;
const weekLabel = (iso: string) => new Date(iso + "T00:00:00").toLocaleDateString("ru-RU", { day: "numeric", month: "short" });

// Сводка по проекту: где задачи застревают, кто загружен, что просрочено, как идёт согласование
export default function Analytics({ projectId }: { projectId: number }) {
  const [d, setD] = useState<AnalyticsData | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setD(null); setError("");
    api.analytics(projectId).then(setD).catch((e) => setError((e as Error).message));
  }, [projectId]);

  if (error) return <p className="error">{error}</p>;
  if (!d) return <p className="muted">Считаем…</p>;

  const s = d.summary;
  const cards: [string, number, boolean?][] = [
    ["Всего задач", s.total], ["Готово", s.done], ["В работе", s.in_progress],
    ["Просрочено", s.overdue, s.overdue > 0], ["Ждут заказчика", s.awaiting_client],
    ["Замечания заказчика", s.changes_requested, s.changes_requested > 0], ["Без исполнителя", s.unassigned, s.unassigned > 0],
  ];
  const stages = d.stages.filter((x) => !x.is_last);
  const maxStage = Math.max(0, ...stages.map((x) => Math.max(x.avg_days ?? 0, x.current_age_days ?? 0)));
  const maxLoad = Math.max(0, ...d.workload.map((w) => w.open));
  const maxWeek = Math.max(0, ...d.throughput.map((w) => w.done));
  const a = d.approval;

  return (
    <div className="analytics">
      <div className="stats">
        {cards.map(([label, value, warn]) => (
          <div key={label} className={warn ? "stat warn" : "stat"}><span>{label}</span><b>{value}</b></div>
        ))}
      </div>

      <section className="an-section">
        <h3>Время в этапах</h3>
        <p className="muted">Сколько в среднем задачи проводят в этапе и как давно стоят там сейчас. Считается по журналу переносов.</p>
        {stages.map((st) => (
          <div key={st.id} className="bar-row">
            <div className="bar-label">
              {st.name}
              {st.id === d.bottleneck_stage_id && <span className="tag-warn">узкое место</span>}
            </div>
            <div className="bar-col">
              <div className="bar"><i style={{ width: width(st.avg_days ?? 0, maxStage) }} /></div>
              <div className="bar slim"><i className="now" style={{ width: width(st.current_age_days ?? 0, maxStage) }} /></div>
            </div>
            <div className="bar-note">
              {st.samples > 0 ? `в среднем ${fmtDays(st.avg_days)}` : "переходов ещё нет"}
              {st.current_age_days != null && <> · сейчас стоят {fmtDays(st.current_age_days)}</>}
              <br />задач: {st.wip}{st.wip_limit ? ` из ${st.wip_limit}` : ""}
              {st.wip_limit && st.wip >= st.wip_limit ? " · лимит исчерпан" : ""}
            </div>
          </div>
        ))}
      </section>

      <section className="an-section">
        <h3>Загрузка исполнителей</h3>
        {d.workload.length === 0 ? <p className="muted">Открытых задач нет.</p> : d.workload.map((w) => (
          <div key={w.user_id ?? "none"} className="bar-row">
            <div className="bar-label">{w.name}</div>
            <div className="bar-col"><div className="bar"><i style={{ width: width(w.open, maxLoad) }} /></div></div>
            <div className="bar-note">
              задач: {w.open}{w.points ? ` · ${w.points} SP` : ""}
              {w.overdue > 0 && <span className="tag-warn">просрочено {w.overdue}</span>}
            </div>
          </div>
        ))}
      </section>

      <section className="an-section">
        <h3>Завершено по неделям</h3>
        {maxWeek === 0 && <p className="muted">Завершённых задач пока нет.</p>}
        <div className="weeks">
          {d.throughput.map((w) => (
            <div key={w.start} className="week" title={`Неделя с ${weekLabel(w.start)}`}>
              <span className="week-n">{w.done || ""}</span>
              <div className="week-bar"><i style={{ height: width(w.done, maxWeek) }} /></div>
              <span className="muted">{weekLabel(w.start)}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="an-section">
        <h3>Скорость и согласование</h3>
        <div className="stats">
          <div className="stat"><span>Цикл задачи, среднее</span><b>{fmtDays(d.cycle.avg_days)}</b></div>
          <div className="stat"><span>Цикл задачи, медиана</span><b>{fmtDays(d.cycle.median_days)}</b></div>
          <div className="stat"><span>Заказчик решает за</span><b>{fmtDays(a.avg_wait_days)}</b></div>
          <div className="stat"><span>Принято / замечаний</span><b>{a.approved} / {a.changes}</b></div>
          <div className="stat"><span>Доля замечаний</span><b>{a.changes_share == null ? "—" : `${Math.round(a.changes_share * 100)}%`}</b></div>
        </div>
        <p className="muted">Цикл считается от создания задачи до входа в последний этап (по {d.cycle.samples} завершённым).</p>
      </section>

      <section className="an-section">
        <h3>Просрочено</h3>
        {d.overdue.length === 0 ? <p className="muted">Просроченных задач нет.</p> : (
          <ul className="late-list">
            {d.overdue.map((o) => (
              <li key={o.id}><strong>{o.title}</strong><span className="muted">{o.assignee ?? "без исполнителя"}</span><span className="tag-warn">{o.days_late} дн.</span></li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
