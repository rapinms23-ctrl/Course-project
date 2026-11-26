import { useEffect, useState } from "react";
import { api, Role, User } from "./api";

const ROLES: Record<Role, string> = { admin: "Администратор", art_director: "Арт-директор", artist: "Исполнитель", client: "Заказчик" };
const PROJECT_ROLES: Role[] = ["art_director", "artist", "client"];
const GLOBAL: [Role, string][] = [["admin", "Администратор"], ["art_director", "Может создавать проекты"], ["artist", "Обычный"]];
const initials = (name: string) => name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
const defaultRole = (u: User): Role => (u.role === "admin" || u.role === "art_director" ? "art_director" : u.role === "client" ? "client" : "artist");

// Участники проекта. Роль задаётся в рамках проекта: один человек может быть арт-директором в одном и исполнителем в другом.
export default function Members({ projectId, ownerId, me, globalAdmin, members, onChanged, onClose }: {
  projectId: number; ownerId: number; me: User; globalAdmin: boolean; members: User[];
  onChanged: () => void; onClose: () => void;
}) {
  const [all, setAll] = useState<User[]>([]);
  const [choice, setChoice] = useState("");
  const [newRole, setNewRole] = useState<Role | "">("");
  const [error, setError] = useState("");
  const loadAll = () => api.users().then(setAll).catch((e) => setError((e as Error).message));
  useEffect(() => { loadAll(); }, []);
  const candidates = all.filter((u) => !members.some((m) => m.id === u.id));
  const picked = candidates.find((u) => String(u.id) === choice);

  const run = async (fn: () => Promise<unknown>) => {
    setError("");
    try { await fn(); onChanged(); await loadAll(); } catch (e) { setError((e as Error).message); }
  };

  return (
    <div className="panel" role="dialog" aria-label="Участники проекта">
      <header>
        <h2>Участники проекта</h2>
        <button className="link" onClick={onClose}>Закрыть</button>
      </header>
      {error && <p className="error">{error}</p>}
      <p className="muted" style={{ margin: 0 }}>Доступ к проекту есть только у участников (администратор видит все проекты). Роль действует внутри этого проекта.</p>
      <ul className="pins">
        {members.map((m) => (
          <li key={m.id} style={{ cursor: "default", alignItems: "center" }}>
            <span className="avatar">{initials(m.name)}</span>
            <div><strong>{m.name}</strong><p className="muted">{m.email}</p></div>
            {m.id === ownerId ? (
              <span className="muted">владелец · {ROLES[m.role]}</span>
            ) : (
              <>
                <select value={m.role} onChange={(e) => run(() => api.setMemberRole(projectId, m.id, e.target.value as Role))}>
                  {PROJECT_ROLES.map((r) => <option key={r} value={r}>{ROLES[r]}</option>)}
                </select>
                <button className="link" onClick={() => run(() => api.removeMember(projectId, m.id))}>Убрать</button>
              </>
            )}
            {globalAdmin && (
              <select value={m.global_role === "client" ? "artist" : m.global_role} title="Права в системе"
                      onChange={(e) => run(() => api.setGlobalRole(m.id, e.target.value as Role))}>
                {GLOBAL.map(([r, label]) => <option key={r} value={r}>{label}</option>)}
              </select>
            )}
          </li>
        ))}
      </ul>
      <div className="dep-add">
        <select value={choice} onChange={(e) => { setChoice(e.target.value); setNewRole(""); }}>
          <option value="">Добавить участника…</option>
          {candidates.map((u) => <option key={u.id} value={u.id}>{u.name} · {u.email}</option>)}
        </select>
        <select value={newRole || (picked ? defaultRole(picked) : "artist")} onChange={(e) => setNewRole(e.target.value as Role)} disabled={!picked}>
          {PROJECT_ROLES.map((r) => <option key={r} value={r}>{ROLES[r]}</option>)}
        </select>
        <button disabled={!picked}
                onClick={() => picked && run(() => api.addMember(projectId, picked.id, (newRole || defaultRole(picked)) as Role)).then(() => setChoice(""))}>Добавить</button>
      </div>
      {globalAdmin && <p className="muted" style={{ margin: 0 }}>Второй список в строке участника — права в системе: «Может создавать проекты» нужно арт-директору, чтобы заводить свои проекты.</p>}
    </div>
  );
}
