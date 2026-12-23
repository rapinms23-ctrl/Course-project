import { useCallback, useEffect, useState } from "react";
import { api, Asset, Board, Pin, Task, User } from "./api";
import { isSatisfied } from "./depUtil";
import Viewer from "./Viewer";

const fmtSize = (b: number) => (b < 1048576 ? `${Math.max(1, Math.round(b / 1024))} КБ` : `${(b / 1048576).toFixed(1)} МБ`);
const when = (iso: string) => new Date(iso).toLocaleString("ru-RU", { dateStyle: "medium", timeStyle: "short" });

export default function TaskPanel({ task, user, users, board, onBoardChanged, onClose }: {
  task: Task; user: User; users: User[]; board: Board; onBoardChanged: () => void; onClose: () => void;
}) {
  const [assets, setAssets] = useState<Asset[]>([]);
  const [assetId, setAssetId] = useState<number | null>(null);
  const [versionId, setVersionId] = useState<number | null>(null);
  const [pins, setPins] = useState<Pin[]>([]);
  const [pinMode, setPinMode] = useState(false);
  const [draft, setDraft] = useState<[number, number, number] | null>(null);
  const [draftNormal, setDraftNormal] = useState<[number, number, number] | null>(null);
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<number | null>(null);
  const [replyText, setReplyText] = useState("");
  const [error, setError] = useState("");
  const [depChoice, setDepChoice] = useState("");
  const [depStage, setDepStage] = useState("");
  const [rework, setRework] = useState(false);
  const [reworkText, setReworkText] = useState("");
  const [triageStage, setTriageStage] = useState("");

  // user здесь уже с ролью в этом проекте
  const role = user.role;
  const isClient = role === "client";
  const isManager = role === "admin" || role === "art_director";
  const canUpload = !isClient;
  const canPin = isManager || isClient;
  const canResolve = isManager || role === "artist";
  const canEditTask = isManager || (role === "artist" && (task.creator_id === user.id || task.assignee_id === user.id));
  const current = board.tasks.find((t) => t.id === task.id) ?? task;   // свежая версия карточки

  const loadAssets = useCallback(async (focusLast = false) => {
    try {
      const list = await api.assets(task.id);
      setAssets(list);
      const cur = list.find((a) => a.id === assetId) ?? list[0];
      if (cur) {
        setAssetId(cur.id);
        if (focusLast || !cur.versions.some((v) => v.id === versionId)) setVersionId(cur.versions[cur.versions.length - 1].id);
      }
    } catch (e) { setError((e as Error).message); }
  }, [task.id, assetId, versionId]);

  useEffect(() => { loadAssets(); /* eslint-disable-next-line */ }, [task.id]);
  useEffect(() => {
    setPins([]); setDraft(null); setSelected(null);
    if (versionId) api.pins(versionId).then(setPins).catch((e) => setError((e as Error).message));
  }, [versionId]);

  const asset = assets.find((a) => a.id === assetId);
  const version = asset?.versions.find((v) => v.id === versionId);
  const latest = asset?.versions[asset.versions.length - 1];
  const verNo = version?.version ?? 1;
  const shotName = `${(asset?.name ?? "model").replace(/\.glb$/i, "")}_v${verNo}`;
  // сотрудники скачивают любую версию, заказчик только последнюю и только если это разрешено
  const canDownload = !!version && (!isClient || (version.id === latest?.id && current.allow_download));

  // ---- модели ----
  async function upload(file: File | undefined, asNewVersion: boolean) {
    if (!file) return;
    setError("");
    try {
      const res = await api.upload(task.id, file, asNewVersion ? assetId ?? undefined : undefined);
      setAssetId(res.id);
      setVersionId(res.versions[res.versions.length - 1].id);
      await loadAssets(true);
    } catch (e) { setError((e as Error).message); }
  }

  async function download() {
    if (!version || !asset) return;
    setError("");
    try {
      const url = URL.createObjectURL(await api.downloadBlob(version.id));
      const a = document.createElement("a");
      a.href = url;
      a.download = `${shotName}.glb`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setError((e as Error).message); }
  }

  // ---- метки и ответы ----
  async function savePin() {
    if (!draft || !versionId || !text.trim()) return;
    try {
      const pin = await api.addPin(versionId, ...draft, text.trim(), draftNormal);
      setPins((p) => [...p, pin]); setDraft(null); setText(""); setPinMode(false); setSelected(pin.id);
    } catch (e) { setError((e as Error).message); }
  }
  async function toggle(p: Pin) {
    try {
      const upd = await api.resolvePin(p.id, !p.resolved);
      setPins((all) => all.map((x) => (x.id === upd.id ? upd : x)));
    } catch (e) { setError((e as Error).message); }
  }
  async function sendReply(p: Pin) {
    if (!replyText.trim()) return;
    try {
      const upd = await api.addReply(p.id, replyText.trim());
      setPins((all) => all.map((x) => (x.id === upd.id ? upd : x)));
      setReplyText("");
    } catch (e) { setError((e as Error).message); }
  }

  // ---- параметры задачи ----
  const patch = async (body: Parameters<typeof api.patchTask>[1]) => {
    setError("");
    try { await api.patchTask(task.id, body); onBoardChanged(); } catch (e) { setError((e as Error).message); }
  };
  const assigneeName = users.find((u) => u.id === current.assignee_id)?.name;

  // ---- согласование ----
  const approvalStage = board.stages.find((s) => s.is_approval);
  const canDecide = (isClient || role === "admin") && current.approval_status === "pending";
  const canTriage = isManager && current.approval_status === "changes" && !!approvalStage && current.stage_id === approvalStage.id;
  const approved = assets.flatMap((a) => a.versions.filter((v) => current.approval_versions.includes(v.id)).map((v) => ({ a, v })));
  const newerAfterApproval = approved.filter(({ a, v }) => a.versions[a.versions.length - 1].version > v.version);

  async function decide(decision: "approve" | "changes") {
    setError("");
    try {
      // заказчик подтверждает, что видел именно последние версии; если появилась новая, сервер откажет
      const versions = assets.map((a) => a.versions[a.versions.length - 1].id);
      await api.decide(task.id, decision, decision === "changes" ? reworkText : "", versions);
      setRework(false); setReworkText("");
      onBoardChanged();
    } catch (e) {
      const msg = (e as Error).message;
      setError(msg);
      if (msg.includes("новая версия")) loadAssets(true);
    }
  }
  async function sendRework() {
    setError("");
    try { await api.rework(task.id, Number(triageStage)); setTriageStage(""); onBoardChanged(); }
    catch (e) { setError((e as Error).message); }
  }

  async function removeTask() {
    const links = board.dependencies.filter((d) => d.task_id === task.id || d.depends_on_id === task.id).length;
    const msg = `Удалить задачу «${current.title}»? Модели и метки задачи тоже будут удалены.` +
      (links ? ` Связей с другими задачами: ${links}, они удалятся вместе с ней.` : "");
    if (!confirm(msg)) return;
    setError("");
    try { await api.deleteTask(task.id, links > 0); onClose(); onBoardChanged(); }
    catch (e) { setError((e as Error).message); }
  }

  // ---- зависимости ----
  const byId = new Map(board.tasks.map((t) => [t.id, t]));
  const myDeps = board.dependencies.filter((d) => d.task_id === task.id);
  const succs = board.dependencies.filter((d) => d.depends_on_id === task.id).map((d) => byId.get(d.task_id)).filter(Boolean) as Task[];
  const candidates = board.tasks.filter((t) => t.id !== task.id && !myDeps.some((d) => d.depends_on_id === t.id));
  const stageName = (id: number) => board.stages.find((s) => s.id === id)?.name ?? "";

  async function addDep() {
    if (!depChoice) return;
    setError("");
    try { await api.addDependency(task.id, Number(depChoice), depStage ? Number(depStage) : null); setDepChoice(""); setDepStage(""); onBoardChanged(); }
    catch (e) { setError((e as Error).message); }
  }
  async function removeDep(id: number) {
    setError("");
    try { await api.removeDependency(task.id, id); onBoardChanged(); } catch (e) { setError((e as Error).message); }
  }

  return (
    <div className="panel" role="dialog" aria-label={task.title}>
      <header>
        {canEditTask ? (
          <input className="title-input" key={"t" + current.title} defaultValue={current.title} maxLength={300} aria-label="Название задачи"
                 onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== current.title) patch({ title: v }); else e.target.value = current.title; }} />
        ) : <h2>{current.title}</h2>}
        <button className="link" onClick={onClose}>Закрыть</button>
      </header>
      {error && <p className="error">{error}</p>}
      {current.from_client && <p className="tag" style={{ margin: 0 }}>Запрос заказчика</p>}
      {canEditTask ? (
        <div className="task-fields">
          <textarea key={"d" + current.description} defaultValue={current.description} placeholder="Описание задачи" maxLength={10000}
                    onBlur={(e) => { if (e.target.value !== current.description) patch({ description: e.target.value }); }} />
          <label>Оценка, SP
            <input type="number" min={0} max={100} key={"s" + current.story_points} defaultValue={current.story_points ?? ""}
                   onBlur={(e) => { const v = e.target.value === "" ? null : Number(e.target.value); if (v !== current.story_points) patch({ story_points: v }); }} />
          </label>
          <label>Срок
            <input type="date" key={"u" + current.due_date} defaultValue={current.due_date ?? ""}
                   onChange={(e) => patch({ due_date: e.target.value || null })} />
          </label>
        </div>
      ) : (
        <>
          {current.description && <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{current.description}</p>}
          {(current.due_date || (current.story_points != null && !isClient)) && (
            <p className="muted" style={{ margin: 0 }}>
              {current.story_points != null && !isClient ? `Оценка: ${current.story_points} SP` : ""}
              {current.story_points != null && !isClient && current.due_date ? " · " : ""}
              {current.due_date ? `Срок: ${new Date(current.due_date + "T00:00:00").toLocaleDateString("ru-RU")}` : ""}
            </p>
          )}
        </>
      )}

      {current.approval_status !== "none" && (
        <section className={`approval ${current.approval_status}`}>
          <strong>
            {current.approval_status === "pending" && (isClient ? "Модель ждёт вашего решения" : "Ждёт решения заказчика")}
            {current.approval_status === "approved" && (isClient ? "✓ Вы приняли работу" : "✓ Принято заказчиком")}
            {current.approval_status === "changes" && (canTriage || (approvalStage && current.stage_id === approvalStage.id)
              ? "↩ Заказчик просит доработку" : "↩ Доработка по замечаниям заказчика")}
          </strong>
          {current.approval_status !== "pending" && current.approval_at && <span className="muted"> · {when(current.approval_at)}</span>}
          {current.approval_comment && current.approval_status !== "pending" && <p>{current.approval_comment}</p>}
          {approved.length > 0 && <p className="muted">Версии на момент решения: {approved.map(({ a, v }) => `${a.name} v${v.version}`).join(", ")}</p>}
          {newerAfterApproval.length > 0 && (
            <p className="appr changes">После решения загружена новая версия: {newerAfterApproval.map(({ a }) => `${a.name} v${a.versions[a.versions.length - 1].version}`).join(", ")}</p>
          )}
          {canTriage && (
            <div className="approval-actions">
              <select value={triageStage} onChange={(e) => setTriageStage(e.target.value)}>
                <option value="">В какой этап вернуть задачу…</option>
                {board.stages.filter((s) => s.id !== approvalStage!.id).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
              <button className="btn-warn" disabled={!triageStage} onClick={sendRework}>Вернуть</button>
            </div>
          )}
          {canDecide && !rework && (
            <div className="approval-actions">
              <button className="btn-primary" onClick={() => decide("approve")}>Принять</button>
              <button className="btn-warn" onClick={() => setRework(true)}>Нужна доработка…</button>
            </div>
          )}
          {canDecide && rework && (
            <div className="pin-form">
              <textarea autoFocus placeholder="Что нужно доработать? (обязательно)" value={reworkText} onChange={(e) => setReworkText(e.target.value)} />
              <div className="approval-actions">
                <button className="btn-warn" disabled={!reworkText.trim()} onClick={() => decide("changes")}>Отправить замечание</button>
                <button className="link" onClick={() => setRework(false)}>Отмена</button>
              </div>
            </div>
          )}
        </section>
      )}

      {!isClient && (
        <div className="assignee-row">
          <span className="muted">Исполнитель</span>
          {isManager ? (
            <select value={current.assignee_id ?? ""} onChange={(e) => patch({ assignee_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">— не назначен —</option>
              {users.filter((u) => u.role !== "client").map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
            </select>
          ) : <strong>{assigneeName ?? "не назначен"}</strong>}
        </div>
      )}

      {isManager && (
        <div className="client-opts">
          <label className="check">
            <input type="checkbox" checked={current.client_visible} onChange={(e) => patch({ client_visible: e.target.checked })} />
            Видна заказчику
          </label>
          <label className="check" title="Заказчик сможет скачать только последнюю версию модели">
            <input type="checkbox" disabled={!current.client_visible} checked={current.allow_download}
                   onChange={(e) => patch({ allow_download: e.target.checked })} />
            Заказчик может скачивать последнюю версию
          </label>
        </div>
      )}

      <div className="toolbar">
        {assets.length > 0 && (
          <select value={assetId ?? ""} onChange={(e) => { const a = assets.find((x) => x.id === Number(e.target.value))!; setAssetId(a.id); setVersionId(a.versions[a.versions.length - 1].id); }}>
            {assets.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        )}
        {asset && (
          <select value={versionId ?? ""} onChange={(e) => setVersionId(Number(e.target.value))}>
            {asset.versions.map((v) => (
              <option key={v.id} value={v.id}>v{v.version} · {fmtSize(v.size_bytes)}{v.id === latest?.id ? " · последняя" : ""}</option>
            ))}
          </select>
        )}
        {canUpload && (
          <>
            {asset && <label className="btn">Новая версия<input hidden type="file" accept=".glb" onChange={(e) => { upload(e.target.files?.[0], true); e.target.value = ""; }} /></label>}
            <label className="btn">Новая модель<input hidden type="file" accept=".glb" onChange={(e) => { upload(e.target.files?.[0], false); e.target.value = ""; }} /></label>
          </>
        )}
        {canDownload && <button className="btn" onClick={download} title={isClient ? "Последняя версия модели (.glb)" : "Скачать выбранную версию (.glb)"}>Скачать .glb</button>}
        {canPin && versionId && (
          <button className={pinMode ? "btn on" : "btn"} onClick={() => { setPinMode(!pinMode); setDraft(null); }}>
            {pinMode ? "Кликните по модели" : "Поставить метку"}
          </button>
        )}
      </div>
      {isClient && version && version.id !== latest?.id && (
        <p className="muted" style={{ margin: 0 }}>Вы смотрите не последнюю версию. Скачать можно только последнюю (v{latest?.version}).</p>
      )}

      {versionId ? (
        <Viewer versionId={versionId} pins={pins} draft={draft} selected={selected} pinMode={pinMode}
                onPlace={(p, n) => { setDraft(p); setDraftNormal(n); }} onSelect={setSelected}
                shotName={shotName} allowScreenshot={!isClient} />
      ) : (
        <div className="viewer empty muted">{canUpload ? "Загрузите модель в формате .glb" : "Моделей пока нет"}</div>
      )}

      {draft && (
        <div className="pin-form">
          <textarea autoFocus placeholder="Комментарий к точке" value={text} onChange={(e) => setText(e.target.value)} />
          <button onClick={savePin}>Сохранить метку</button>
          <button className="link" onClick={() => setDraft(null)}>Отмена</button>
        </div>
      )}

      {!isClient && (
        <section className="deps">
          <h3>Зависимости</h3>
          {myDeps.length === 0 ? <p className="muted">Эта задача ни от чего не зависит</p> : (
            <ul className="pins">
              {myDeps.map((d) => {
                const t = byId.get(d.depends_on_id);
                if (!t) return null;
                const ok = isSatisfied(board, d);
                return (
                  <li key={d.depends_on_id} style={{ cursor: "default" }}>
                    <span className={ok ? "dot done" : "dot"} />
                    <div>
                      <strong>{t.title}</strong>
                      <p className="muted">
                        сейчас: {stageName(t.stage_id)} · ждём: {d.until_stage_id ? stageName(d.until_stage_id) : "последний этап"} · {ok ? "условие выполнено" : "ещё нет"}
                      </p>
                    </div>
                    {isManager && <button className="link" onClick={() => removeDep(t.id)}>Убрать</button>}
                  </li>
                );
              })}
            </ul>
          )}
          {succs.length > 0 && <p className="muted">Блокирует: {succs.map((t) => t.title).join(", ")}</p>}
          {isManager && candidates.length > 0 && (
            <div className="dep-add">
              <select value={depChoice} onChange={(e) => setDepChoice(e.target.value)}>
                <option value="">Задача, от которой зависит эта…</option>
                {candidates.map((t) => <option key={t.id} value={t.id}>{t.title}</option>)}
              </select>
              <select value={depStage} onChange={(e) => setDepStage(e.target.value)} title="До какого этапа должна дойти та задача">
                <option value="">ждать последний этап</option>
                {board.stages.map((s) => <option key={s.id} value={s.id}>ждать этап «{s.name}»</option>)}
              </select>
              <button onClick={addDep} disabled={!depChoice}>Добавить</button>
            </div>
          )}
        </section>
      )}

      <ul className="pins">
        {pins.map((p, i) => (
          <li key={p.id} className={p.id === selected ? "sel" : ""} style={{ flexWrap: "wrap" }} onClick={() => setSelected(p.id)}>
            <span className={p.resolved ? "pin-num done" : "pin-num"}>{p.resolved ? "✓" : i + 1}</span>
            <div>
              <strong>{p.author_name}</strong><p>{p.text}</p>
              {p.id !== selected && p.replies.length > 0 && <p className="muted">💬 {p.replies.length}</p>}
            </div>
            {canResolve && <button className="link" onClick={(e) => { e.stopPropagation(); toggle(p); }}>{p.resolved ? "Вернуть" : "Решено"}</button>}
            {p.id === selected && (
              <div className="replies" onClick={(e) => e.stopPropagation()}>
                {p.replies.map((r) => (
                  <div key={r.id} className="reply"><strong>{r.author_name}</strong> <span className="muted">{when(r.created_at)}</span><p>{r.text}</p></div>
                ))}
                <div className="reply-form">
                  <input placeholder="Ответить…" value={replyText} onChange={(e) => setReplyText(e.target.value)}
                         onKeyDown={(e) => { if (e.key === "Enter") sendReply(p); }} />
                  <button disabled={!replyText.trim()} onClick={() => sendReply(p)}>Ответить</button>
                </div>
              </div>
            )}
          </li>
        ))}
        {versionId && pins.length === 0 && <li className="muted">Меток на этой версии нет</li>}
      </ul>
      {isManager && <button className="btn-danger" onClick={removeTask}>Удалить задачу</button>}
    </div>
  );
}
