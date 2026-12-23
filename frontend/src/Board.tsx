import { useMemo, useRef, useState } from "react";
import {
  closestCorners, DndContext, DragEndEvent, DragOverEvent, DragOverlay, DragStartEvent,
  KeyboardSensor, PointerSensor, useDroppable, useSensor, useSensors,
} from "@dnd-kit/core";
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Board as BoardData, Stage, Task, User } from "./api";

type Cols = Record<number, number[]>; // stageId -> id задач в порядке отображения
type DepInfo = Record<number, { waiting: string[]; total: number }>;

const isStage = (id: string | number) => String(id).startsWith("stage-");
const taskOf = (id: string | number) => Number(String(id).replace("task-", ""));
function containerOf(cols: Cols, id: string | number): number | undefined {
  if (isStage(id)) return Number(String(id).replace("stage-", ""));
  const t = taskOf(id);
  const key = Object.keys(cols).find((k) => cols[Number(k)].includes(t));
  return key === undefined ? undefined : Number(key);
}
const initials = (name: string) => name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();

const shortDate = (d: string) => new Date(d + "T00:00:00").toLocaleDateString("ru-RU", { day: "numeric", month: "short" });

function Card({ task, dep, assignee, dim, triage, done, clientView, canEdit, onOpen }: {
  task: Task; dep?: DepInfo[number]; assignee?: User; dim: boolean; triage: boolean; done: boolean; clientView: boolean;
  canEdit: boolean; onOpen: (t: Task) => void;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: `task-${task.id}`, disabled: !canEdit,
  });
  return (
    <article ref={setNodeRef} {...attributes} {...listeners}
             style={{ transform: CSS.Transform.toString(transform), transition }}
             className={`card${canEdit ? " draggable" : ""}${isDragging ? " dragging" : ""}${dim ? " dim" : ""}`}>
      <p className="title" onClick={() => onOpen(task)}>{task.title}</p>
      {task.from_client && <p className="tag">Запрос заказчика</p>}
      {!clientView && task.client_visible && <p className="tag muted-tag">Видна заказчику</p>}
      {assignee && <p className="assignee"><span className="avatar">{initials(assignee.name)}</span>{assignee.name}</p>}
      {((task.story_points != null && !clientView) || task.due_date) && (
        <p className="meta">
          {task.story_points != null && !clientView && <span className="chip" title="Оценка в story points">{task.story_points} SP</span>}
          {task.due_date && (
            <span className={`chip${!done && new Date(task.due_date + "T23:59:59") < new Date() ? " late" : ""}`} title="Срок">до {shortDate(task.due_date)}</span>
          )}
        </p>
      )}
      {task.approval_status === "pending" && (
        <p className="appr pending">{clientView ? "Ждёт вашего решения" : "На согласовании у заказчика"}</p>
      )}
      {task.approval_status === "approved" && <p className="appr ok">{clientView ? "✓ Вы приняли" : "✓ Принято заказчиком"}</p>}
      {task.approval_status === "changes" && (
        <p className="appr changes" title={task.approval_comment}>
          {clientView ? "↩ Вы запросили доработку: " : triage ? "↩ Заказчик просит доработку, выберите этап: " : "↩ Доработка: "}
          {task.approval_comment}
        </p>
      )}
      {dep && dep.waiting.length > 0 && (
        <p className="dep wait" title="Пока предшественники не дойдут до нужного этапа, исполнитель не сможет взять задачу в работу">
          🔒 Ждёт: {dep.waiting.join(", ")}
        </p>
      )}
      {dep && dep.total > 0 && dep.waiting.length === 0 && <p className="dep ok">Зависимости выполнены ({dep.total})</p>}
    </article>
  );
}

function Column({ stage, tasks, deps, approvalStageId, lastStageId, userById, me, highlightUserId, canEdit, canManage, onOpen, onSetLimit }: {
  stage: Stage; tasks: Task[]; deps: DepInfo; approvalStageId?: number; lastStageId?: number; userById: Map<number, User>; me: User;
  highlightUserId: number | null; canEdit: boolean; canManage: boolean;
  onOpen: (t: Task) => void; onSetLimit: (stageId: number, limit: number | null) => void;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: `stage-${stage.id}` });
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const finished = useRef(false);  // защита от двойного сохранения (Enter + blur)
  const startEdit = () => { finished.current = false; setValue(stage.wip_limit ? String(stage.wip_limit) : ""); setEditing(true); };
  const save = () => {
    if (finished.current) return;
    finished.current = true;
    setEditing(false);
    const n = value.trim() === "" ? null : Number(value);
    if (n !== null && (!Number.isInteger(n) || n < 1 || n > 99)) return;
    if (n !== stage.wip_limit) onSetLimit(stage.id, n);
  };
  const full = stage.wip_limit !== null && tasks.length >= stage.wip_limit;
  const countText = `${tasks.length}${stage.wip_limit ? ` / ${stage.wip_limit}` : canManage ? " / ∞" : ""}`;
  const clientView = me.role === "client";
  return (
    <section ref={setNodeRef} className={`column${isOver ? " over" : ""}`}>
      <h3>
        <span title={stage.is_approval ? "Здесь заказчик принимает работу" : undefined}>{stage.name}{stage.is_approval ? " ✓" : ""}</span>
        {editing ? (
          <input className="limit-input" type="number" min={1} max={99} autoFocus placeholder="нет"
                 value={value} onChange={(e) => setValue(e.target.value)} onBlur={save}
                 onKeyDown={(e) => { if (e.key === "Enter") save(); if (e.key === "Escape") { finished.current = true; setEditing(false); } }} />
        ) : canManage ? (
          <button className={full ? "count count-btn full" : "count count-btn muted"} onClick={startEdit}
                  title="Изменить WIP-лимит (пусто — без лимита)">{countText}</button>
        ) : (
          <span className={full ? "count full" : "count muted"} title={stage.wip_limit ? "WIP-лимит этапа" : undefined}>{countText}</span>
        )}
      </h3>
      <SortableContext items={tasks.map((t) => `task-${t.id}`)} strategy={verticalListSortingStrategy}>
        {tasks.map((t) => (
          <Card key={t.id} task={t} dep={deps[t.id]} onOpen={onOpen} clientView={clientView}
                triage={t.stage_id === approvalStageId} done={t.stage_id === lastStageId}
                assignee={t.assignee_id ? userById.get(t.assignee_id) : undefined}
                dim={highlightUserId !== null && t.assignee_id !== highlightUserId}
                // исполнитель двигает только свои задачи (создал или назначен)
                canEdit={canEdit && (me.role !== "artist" || t.assignee_id === me.id || t.creator_id === me.id)} />
        ))}
      </SortableContext>
      {tasks.length === 0 && <p className="drop-hint muted">{canEdit ? "Перетащите задачу сюда" : "Пусто"}</p>}
    </section>
  );
}

export default function KanbanBoard({ board, deps, me, users, highlightUserId, canEdit, canManage, onMove, onOpen, onSetLimit }: {
  board: BoardData; deps: DepInfo; me: User; users: User[]; highlightUserId: number | null; canEdit: boolean; canManage: boolean;
  onMove: (taskId: number, stageId: number, index: number) => void; onOpen: (t: Task) => void;
  onSetLimit: (stageId: number, limit: number | null) => void;
}) {
  const [dragging, setDragging] = useState<Task | null>(null);
  const [live, setLive] = useState<Cols | null>(null); // порядок во время перетаскивания
  const base = useMemo(() => {
    const c: Cols = {};
    board.stages.forEach((s) => { c[s.id] = []; });
    board.tasks.forEach((t) => c[t.stage_id]?.push(t.id));
    return c;
  }, [board]);
  const byId = useMemo(() => new Map(board.tasks.map((t) => [t.id, t])), [board.tasks]);
  const userById = useMemo(() => new Map(users.map((u) => [u.id, u])), [users]);
  const approvalStageId = board.stages.find((s) => s.is_approval)?.id;
  const lastStageId = board.stages[board.stages.length - 1]?.id;
  const cols = live ?? base;

  // distance: короткий клик по названию открывает карточку, а не начинает перетаскивание
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const start = (e: DragStartEvent) => setDragging(byId.get(taskOf(e.active.id)) ?? null);

  // при заходе в другую колонку карточка сразу «вставляется» туда, чтобы соседи раздвинулись
  const over = ({ active, over }: DragOverEvent) => {
    if (!over) return;
    const cur = live ?? base;
    const from = containerOf(cur, active.id);
    const to = containerOf(cur, over.id);
    if (from === undefined || to === undefined || from === to) return;
    const id = taskOf(active.id);
    const target = cur[to];
    let at = target.length;
    if (!isStage(over.id)) {
      const translated = active.rect.current.translated;
      const below = !!translated && translated.top > over.rect.top + over.rect.height / 2;
      at = target.indexOf(taskOf(over.id)) + (below ? 1 : 0);
    }
    setLive({ ...cur, [from]: cur[from].filter((i) => i !== id), [to]: [...target.slice(0, at), id, ...target.slice(at)] });
  };

  const end = ({ active, over }: DragEndEvent) => {
    const cur = live ?? base;
    setLive(null);
    setDragging(null);
    const id = taskOf(active.id);
    const task = byId.get(id);
    const to = containerOf(cur, active.id);
    if (!task || !over || to === undefined) return;
    const list = cur[to];
    let index = list.indexOf(id);
    if (!isStage(over.id) && taskOf(over.id) !== id) {
      const oi = list.indexOf(taskOf(over.id));
      if (oi >= 0) index = oi;
    }
    if (to === task.stage_id && index === base[task.stage_id].indexOf(id)) return;
    onMove(id, to, index);
  };

  return (
    <DndContext sensors={sensors} collisionDetection={closestCorners} onDragStart={start} onDragOver={over}
                onDragEnd={end} onDragCancel={() => { setLive(null); setDragging(null); }}>
      <div className="board">
        {board.stages.map((s) => (
          <Column key={s.id} stage={s} deps={deps} approvalStageId={approvalStageId} lastStageId={lastStageId} userById={userById} me={me}
                  highlightUserId={highlightUserId} canEdit={canEdit} canManage={canManage} onOpen={onOpen} onSetLimit={onSetLimit}
                  tasks={(cols[s.id] ?? []).map((id) => byId.get(id)!).filter(Boolean)} />
        ))}
      </div>
      <DragOverlay>{dragging && <article className="card overlay"><p className="title">{dragging.title}</p></article>}</DragOverlay>
    </DndContext>
  );
}
