import { useState } from "react";
import { api, Stage, Task } from "./api";

// Редактор этапов проекта: переименовать, переставить, добавить, удалить (только пустой), отметить этап согласования
export default function Stages({ projectId, stages, tasks, onChanged, onClose }: {
  projectId: number; stages: Stage[]; tasks: Task[]; onChanged: () => void; onClose: () => void;
}) {
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const run = async (fn: () => Promise<unknown>) => {
    setError("");
    try { await fn(); onChanged(); } catch (e) { setError((e as Error).message); }
  };
  const count = (id: number) => tasks.filter((t) => t.stage_id === id).length;
  const move = (i: number, d: number) => {
    const ids = stages.map((s) => s.id);
    const j = i + d;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    run(() => api.reorderStages(projectId, ids));
  };
  const hasApproval = stages.some((s) => s.is_approval);

  return (
    <div className="panel" role="dialog" aria-label="Этапы проекта">
      <header>
        <h2>Этапы проекта</h2>
        <button className="link" onClick={onClose}>Закрыть</button>
      </header>
      {error && <p className="error">{error}</p>}
      <p className="muted" style={{ margin: 0 }}>
        Последний этап считается «завершено» для зависимостей. На этапе согласования заказчик принимает работу
        или просит доработку (только по задачам, открытым ему).
      </p>
      <ul className="stage-list">
        {stages.map((s, i) => (
          <li key={s.id}>
            <input key={s.name + s.id} defaultValue={s.name} aria-label="Название этапа" maxLength={80}
                   onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== s.name) run(() => api.patchStage(s.id, { name: v })); else e.target.value = s.name; }} />
            <label className="check" title="Здесь заказчик принимает работу">
              <input type="radio" name="approval" checked={s.is_approval} onChange={() => run(() => api.patchStage(s.id, { is_approval: true }))} />
              согласование
            </label>
            <span className="muted">{count(s.id)} зад.</span>
            <button className="icon-btn" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Выше">↑</button>
            <button className="icon-btn" disabled={i === stages.length - 1} onClick={() => move(i, 1)} aria-label="Ниже">↓</button>
            <button className="link" disabled={count(s.id) > 0 || stages.length <= 1}
                    title={count(s.id) > 0 ? "Сначала перенесите задачи" : "Удалить этап"}
                    onClick={() => { if (confirm(`Удалить этап «${s.name}»?`)) run(() => api.deleteStage(s.id)); }}>Удалить</button>
          </li>
        ))}
      </ul>
      {hasApproval && (
        <button className="link" onClick={() => run(() => api.patchStage(stages.find((s) => s.is_approval)!.id, { is_approval: false }))}>
          Не использовать этап согласования
        </button>
      )}
      <form className="dep-add" onSubmit={(e) => { e.preventDefault(); if (name.trim()) run(() => api.addStage(projectId, name.trim())).then(() => setName("")); }}>
        <input placeholder="Новый этап (встанет перед согласованием)" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} />
        <button disabled={!name.trim()}>Добавить</button>
      </form>
    </div>
  );
}
