import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, Board, hasToken, Note, Project, Role, setToken, Task, Template, User } from "./api";
import KanbanBoard from "./Board";
import { isSatisfied } from "./depUtil";
import Analytics from "./Analytics";
import Members from "./Members";
import Notifications from "./Notifications";
import Stages from "./Stages";
import TaskPanel from "./TaskPanel";

const ROLE_LABEL: Record<Role, string> = { admin: "Администратор", art_director: "Арт-директор", artist: "Исполнитель", client: "Заказчик" };
const GLOBAL_LABEL: Record<Role, string> = { admin: "Администратор", art_director: "Может создавать проекты", artist: "Пользователь", client: "Пользователь" };
const TEMPLATES: [Template, string][] = [["character", "Персонаж"], ["environment", "Окружение"], ["blank", "Пустой"]];

function Login({ onDone }: { onDone: (u: User) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const res = mode === "login" ? await api.login(email, password) : await api.register(email, name, password);
      setToken(res.access_token);
      onDone(res.user);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <form className="login" onSubmit={submit}>
      <h1>3D Pipeline Manager</h1>
      <input placeholder="Email" value={email} onChange={(e) => setEmail(e.target.value)} />
      {mode === "register" && <input placeholder="Имя" value={name} onChange={(e) => setName(e.target.value)} />}
      <input type="password" placeholder="Пароль" value={password} onChange={(e) => setPassword(e.target.value)} />
      {error && <p className="error">{error}</p>}
      <button type="submit">{mode === "login" ? "Войти" : "Создать аккаунт"}</button>
      <button type="button" className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>
        {mode === "login" ? "Нет аккаунта? Зарегистрироваться" : "Уже есть аккаунт? Войти"}
      </button>
    </form>
  );
}

function BoardView({ projectId, user, focusTaskId, onFocusDone }: {
  projectId: number; user: User; focusTaskId?: number | null; onFocusDone?: () => void;
}) {
  const [board, setBoard] = useState<Board | null>(null);
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");
  const [open, setOpen] = useState<Task | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [newAssignee, setNewAssignee] = useState("");
  const [newVisible, setNewVisible] = useState(false);
  const [onlyMine, setOnlyMine] = useState(false);
  const [showMembers, setShowMembers] = useState(false);
  const [showStages, setShowStages] = useState(false);
  const [view, setView] = useState<"board" | "analytics">("board");

  // роль в этом проекте; user.role — роль в системе
  const role: Role = board?.my_role ?? user.role;
  const me = useMemo<User>(() => ({ ...user, role }), [user, role]);
  const isClient = role === "client";
  const canEdit = !isClient;
  const canManage = role === "admin" || role === "art_director";

  const load = useCallback(() => api.board(projectId).then(setBoard), [projectId]);
  useEffect(() => { setBoard(null); setOpen(null); setError(""); load().catch((e) => setError((e as Error).message)); }, [load]);

  // участники проекта: из них выбирается исполнитель, по ним рисуются имена на карточках
  const myRole = board?.my_role;
  const loadMembers = useCallback(() => {
    if (myRole && myRole !== "client") api.members(projectId).then(setUsers).catch(() => setUsers([]));
  }, [projectId, myRole]);
  useEffect(() => { loadMembers(); }, [loadMembers]);

  // переход из уведомления: открыть нужную задачу (если её ещё нет на доске, один раз перечитываем доску)
  const triedFocus = useRef(false);
  useEffect(() => {
    if (!focusTaskId) { triedFocus.current = false; return; }
    if (!board) return;
    const t = board.tasks.find((x) => x.id === focusTaskId);
    if (t) { setOpen(t); onFocusDone?.(); triedFocus.current = false; }
    else if (!triedFocus.current) { triedFocus.current = true; load().catch(() => {}); }
    else { onFocusDone?.(); triedFocus.current = false; }
  }, [focusTaskId, board, load, onFocusDone]);

  const run = async (fn: () => Promise<unknown>) => {
    setError("");
    try { await fn(); await load(); } catch (e) { setError((e as Error).message); }
  };

  // для каждой задачи: чего она ждёт и сколько у неё зависимостей
  const depInfo = useMemo(() => {
    const res: Record<number, { waiting: string[]; total: number }> = {};
    if (!board) return res;
    const byId = new Map(board.tasks.map((t) => [t.id, t]));
    for (const d of board.dependencies) {
      const e = (res[d.task_id] ??= { waiting: [], total: 0 });
      e.total++;
      const pred = byId.get(d.depends_on_id);
      if (pred && !isSatisfied(board, d)) e.waiting.push(pred.title);
    }
    return res;
  }, [board]);

  // оптимистичный перенос: карточка встаёт на место сразу, при отказе сервера доска перечитывается
  const move = async (taskId: number, stageId: number, index: number) => {
    setError("");
    setBoard((b) => {
      if (!b) return b;
      const task = b.tasks.find((t) => t.id === taskId);
      if (!task) return b;
      const rest = b.tasks.filter((t) => t.id !== taskId);
      const target = rest.filter((t) => t.stage_id === stageId);
      const moved = { ...task, stage_id: stageId };
      const before = target[index];
      const at = before ? rest.indexOf(before) : rest.length;
      return { ...b, tasks: [...rest.slice(0, at), moved, ...rest.slice(at)] };
    });
    try {
      await api.moveTask(taskId, stageId, index);
      await load();   // сервер мог поменять статус согласования
    } catch (e) {
      setError((e as Error).message);
      await load();
    }
  };

  const setLimit = (stageId: number, limit: number | null) => run(() => api.patchStage(stageId, { wip_limit: limit }));

  const submitTask = (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    run(() => api.createTask(projectId, {
      title,
      assignee_id: canManage && newAssignee ? Number(newAssignee) : null,
      client_visible: canManage && newVisible,
    })).then(() => setTitle(""));
  };

  if (!board) return error ? <p className="error">{error}</p> : <p className="muted">Загрузка…</p>;
  return (
    <>
      <div className="board-head">
        <h2>{board.project.name}</h2>
        <span className="muted">{ROLE_LABEL[role]}</span>
        {canManage && (
          <div className="tabs" role="tablist">
            <button className={view === "board" ? "on" : ""} onClick={() => setView("board")}>Доска</button>
            <button className={view === "analytics" ? "on" : ""} onClick={() => setView("analytics")}>Аналитика</button>
          </div>
        )}
        {canManage && <button onClick={() => setShowStages(true)}>Этапы</button>}
        {canManage && <button onClick={() => setShowMembers(true)}>Участники ({users.length})</button>}
      </div>
      {canManage && view === "analytics" ? <Analytics projectId={projectId} /> : (
      <>
      <form className="add-task" onSubmit={submitTask}>
        <input placeholder={isClient ? "Новый запрос к студии" : "Новая задача"} value={title} onChange={(e) => setTitle(e.target.value)} />
        {canManage && (
          <select value={newAssignee} onChange={(e) => setNewAssignee(e.target.value)} title="Исполнитель">
            <option value="">Без исполнителя</option>
            {users.filter((u) => u.role !== "client").map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
          </select>
        )}
        {canManage && (
          <label className="check" title="Заказчик увидит эту задачу и сможет оставлять замечания">
            <input type="checkbox" checked={newVisible} onChange={(e) => setNewVisible(e.target.checked)} /> Видна заказчику
          </label>
        )}
        <button>{isClient ? "Отправить запрос" : "Добавить"}</button>
      </form>
      {canEdit && (
        <label className="only-mine"><input type="checkbox" checked={onlyMine} onChange={(e) => setOnlyMine(e.target.checked)} /> Подсветить мои задачи</label>
      )}
      {error && <p className="error">{error}</p>}
      <KanbanBoard board={board} deps={depInfo} me={me} users={users} highlightUserId={onlyMine ? user.id : null}
                   canEdit={canEdit} canManage={canManage} onMove={move} onOpen={setOpen} onSetLimit={setLimit} />
      </>
      )}
      {showStages && <Stages projectId={projectId} stages={board.stages} tasks={board.tasks}
                             onChanged={load} onClose={() => setShowStages(false)} />}
      {showMembers && <Members projectId={projectId} ownerId={board.project.owner_id} me={me} globalAdmin={user.role === "admin"} members={users}
                               onChanged={() => { loadMembers(); load(); }} onClose={() => setShowMembers(false)} />}
      {open && <TaskPanel task={open} user={me} users={users} board={board} onBoardChanged={load} onClose={() => setOpen(null)} />}
    </>
  );
}

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(!hasToken());
  const [projects, setProjects] = useState<Project[]>([]);
  const [active, setActive] = useState<number | null>(null);
  const [newName, setNewName] = useState("");
  const [template, setTemplate] = useState<Template>("character");
  const [unread, setUnread] = useState(0);
  const [showNotes, setShowNotes] = useState(false);
  const [notes, setNotes] = useState<Note[]>([]);
  const [focus, setFocus] = useState<{ projectId: number; taskId: number | null } | null>(null);
  const clearFocus = useCallback(() => setFocus(null), []);

  useEffect(() => {
    if (hasToken()) api.me().then(setUser).catch(() => setToken(null)).finally(() => setReady(true));
  }, []);
  const loadProjects = useCallback(() => api.projects().then((p) => { setProjects(p); setActive((a) => (a && p.some((x) => x.id === a) ? a : p[0]?.id ?? null)); }), []);
  useEffect(() => { if (user) loadProjects(); }, [user, loadProjects]);

  // счётчик непрочитанных обновляется раз в 20 секунд
  useEffect(() => {
    if (!user) return;
    const tick = () => api.unreadCount().then((r) => setUnread(r.count)).catch(() => {});
    tick();
    const id = setInterval(tick, 20000);
    return () => clearInterval(id);
  }, [user]);
  useEffect(() => { document.title = unread ? `(${unread}) 3D Pipeline Manager` : "3D Pipeline Manager"; }, [unread]);
  useEffect(() => { if (showNotes) api.notifications().then(setNotes).catch(() => {}); }, [showNotes, unread]);

  if (!ready) return null;
  if (!user) return <Login onDone={setUser} />;

  const canCreateProject = user.role === "admin" || user.role === "art_director";
  const readAll = async () => {
    await api.markRead({ all: true });
    setNotes((l) => l.map((n) => ({ ...n, read: true })));
    setUnread(0);
  };
  const openNote = (n: Note) => {
    if (!n.read) {
      api.markRead({ ids: [n.id] }).catch(() => {});
      setNotes((l) => l.map((x) => (x.id === n.id ? { ...x, read: true } : x)));
      setUnread((u) => Math.max(0, u - 1));
    }
    setShowNotes(false);
    if (n.project_id) {
      setActive(n.project_id);
      setFocus(n.task_id ? { projectId: n.project_id, taskId: n.task_id } : null);
    }
  };
  return (
    <div className="shell">
      <aside>
        <button className="bell" onClick={() => setShowNotes(true)} aria-label="Уведомления">
          <span>🔔 Уведомления</span>{unread > 0 && <span className="badge">{unread > 99 ? "99+" : unread}</span>}
        </button>
        <h2>Проекты</h2>
        {projects.map((p) => (
          <button key={p.id} className={p.id === active ? "nav active" : "nav"} onClick={() => setActive(p.id)}>{p.name}</button>
        ))}
        {canCreateProject && (
          <form className="new-project" onSubmit={async (e) => {
            e.preventDefault();
            if (!newName.trim()) return;
            const p = await api.createProject(newName, template);
            setNewName(""); setActive(p.id); loadProjects();
          }}>
            <input placeholder="Новый проект" value={newName} onChange={(e) => setNewName(e.target.value)} />
            <select value={template} onChange={(e) => setTemplate(e.target.value as Template)} title="Набор этапов">
              {TEMPLATES.map(([k, label]) => <option key={k} value={k}>Этапы: {label}</option>)}
            </select>
          </form>
        )}
        <div className="me">
          <strong>{user.name}</strong>
          <span className="muted">{GLOBAL_LABEL[user.role]}</span>
          <button className="link" onClick={() => { setToken(null); setUser(null); }}>Выйти</button>
        </div>
      </aside>
      <main>
        {active ? <BoardView projectId={active} user={user} focusTaskId={focus && focus.projectId === active ? focus.taskId : null} onFocusDone={clearFocus} /> : (
          <p className="muted">{canCreateProject ? "Создайте первый проект, чтобы появилась доска." : "Вас пока не добавили ни в один проект. Обратитесь к арт-директору."}</p>
        )}
      </main>
      {showNotes && <Notifications items={notes} onOpen={openNote} onReadAll={readAll} onClose={() => setShowNotes(false)} />}
    </div>
  );
}
