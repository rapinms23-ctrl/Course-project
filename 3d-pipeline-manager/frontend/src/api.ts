export type Role = "admin" | "art_director" | "artist" | "client";
export interface User { id: number; email: string; name: string; role: Role; global_role?: Role }
export interface Project { id: number; owner_id: number; name: string; description: string }
export interface Stage { id: number; name: string; position: number; wip_limit: number | null; is_approval: boolean }
export type Approval = "none" | "pending" | "approved" | "changes";
export interface Task {
  id: number; project_id: number; stage_id: number; title: string; description: string;
  assignee_id: number | null; creator_id: number; story_points: number | null; due_date: string | null;
  client_visible: boolean; allow_download: boolean; from_client: boolean;
  approval_status: Approval; approval_comment: string; approval_at: string | null; approval_versions: number[];
}
export interface AssetVersion { id: number; version: number; size_bytes: number; sha256: string }
export interface Asset { id: number; name: string; versions: AssetVersion[] }
export interface Reply { id: number; author_name: string; text: string; created_at: string }
export interface Pin {
  id: number; author_id: number; author_name: string; x: number; y: number; z: number;
  nx: number | null; ny: number | null; nz: number | null; text: string; resolved: boolean; replies: Reply[];
}
export interface Dep { task_id: number; depends_on_id: number; until_stage_id: number | null }
export interface Board { project: Project; stages: Stage[]; tasks: Task[]; dependencies: Dep[]; my_role: Role }
export interface Note { id: number; kind: string; text: string; project_id: number | null; project_name: string | null; task_id: number | null; created_at: string; read: boolean }
export interface AnalyticsData {
  summary: { total: number; done: number; in_progress: number; overdue: number; awaiting_client: number; changes_requested: number; unassigned: number };
  stages: { id: number; name: string; wip: number; wip_limit: number | null; avg_days: number | null; samples: number; current_age_days: number | null; is_last: boolean }[];
  bottleneck_stage_id: number | null;
  workload: { user_id: number | null; name: string; open: number; points: number; overdue: number }[];
  cycle: { avg_days: number | null; median_days: number | null; samples: number };
  throughput: { start: string; done: number }[];
  approval: { avg_wait_days: number | null; approved: number; changes: number; changes_share: number | null };
  overdue: { id: number; title: string; due_date: string; days_late: number; assignee: string | null }[];
}
export type Template = "character" | "environment" | "blank";

let token: string | null = localStorage.getItem("token");
export const setToken = (t: string | null) => {
  token = t;
  t ? localStorage.setItem("token", t) : localStorage.removeItem("token");
};
export const hasToken = () => !!token;

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch("/api" + path, {
    ...init,
    headers: {
      ...(init.body && typeof init.body === "string" ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Ошибка ${res.status}`);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}
const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

async function blobOf(path: string, forbidden: string): Promise<Blob> {
  const res = await fetch("/api" + path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(res.status === 403 && !body.detail ? forbidden : typeof body.detail === "string" ? body.detail : `Ошибка ${res.status}`);
  }
  return res.blob();
}

export const api = {
  register: (email: string, name: string, password: string) =>
    req<{ access_token: string; user: User }>("/auth/register", json("POST", { email, name, password })),
  login: (email: string, password: string) =>
    req<{ access_token: string; user: User }>("/auth/login", { method: "POST", body: new URLSearchParams({ username: email, password }) }),
  me: () => req<User>("/auth/me"),

  // проекты и доска
  projects: () => req<Project[]>("/projects"),
  createProject: (name: string, template: Template) => req<Project>("/projects", json("POST", { name, template })),
  board: (id: number) => req<Board>(`/projects/${id}/board`),

  // этапы
  addStage: (projectId: number, name: string) => req<Stage>(`/projects/${projectId}/stages`, json("POST", { name })),
  patchStage: (stageId: number, body: { name?: string; wip_limit?: number | null; is_approval?: boolean }) =>
    req<Stage>(`/stages/${stageId}`, json("PATCH", body)),
  deleteStage: (stageId: number) => req<void>(`/stages/${stageId}`, { method: "DELETE" }),
  reorderStages: (projectId: number, ids: number[]) => req<Stage[]>(`/projects/${projectId}/stages/reorder`, json("POST", { ids })),

  // задачи
  createTask: (projectId: number, body: { title: string; assignee_id?: number | null; client_visible?: boolean }) =>
    req<Task>(`/projects/${projectId}/tasks`, json("POST", body)),
  patchTask: (taskId: number, body: Partial<{ title: string; description: string; story_points: number | null; due_date: string | null;
                                             assignee_id: number | null; client_visible: boolean; allow_download: boolean }>) =>
    req<Task>(`/tasks/${taskId}`, json("PATCH", body)),
  deleteTask: (taskId: number, confirm: boolean) => req<void>(`/tasks/${taskId}?confirm=${confirm}`, { method: "DELETE" }),
  moveTask: (taskId: number, stage_id: number, index: number) => req<Task>(`/tasks/${taskId}/move`, json("POST", { stage_id, index })),
  addDependency: (taskId: number, dependsOnId: number, untilStageId: number | null) =>
    req<Dep>(`/tasks/${taskId}/dependencies`, json("POST", { depends_on_id: dependsOnId, until_stage_id: untilStageId })),
  removeDependency: (taskId: number, dependsOnId: number) =>
    req<void>(`/tasks/${taskId}/dependencies/${dependsOnId}`, { method: "DELETE" }),

  // согласование
  decide: (taskId: number, decision: "approve" | "changes", comment: string, versions: number[]) =>
    req<Task>(`/tasks/${taskId}/approval`, json("POST", { decision, comment, versions })),
  rework: (taskId: number, stageId: number) => req<Task>(`/tasks/${taskId}/rework`, json("POST", { stage_id: stageId })),

  // команда
  users: () => req<User[]>("/users"),
  members: (projectId: number) => req<User[]>(`/projects/${projectId}/members`),
  addMember: (projectId: number, userId: number, role: Role) =>
    req<User[]>(`/projects/${projectId}/members`, json("POST", { user_id: userId, role })),
  setMemberRole: (projectId: number, userId: number, role: Role) =>
    req<User[]>(`/projects/${projectId}/members/${userId}`, json("PATCH", { role })),
  removeMember: (projectId: number, userId: number) =>
    req<User[]>(`/projects/${projectId}/members/${userId}`, { method: "DELETE" }),
  setGlobalRole: (userId: number, role: Role) => req<User>(`/users/${userId}/role`, json("PATCH", { role })),

  analytics: (projectId: number) => req<AnalyticsData>(`/projects/${projectId}/analytics`),

  // уведомления
  notifications: () => req<Note[]>("/notifications"),
  unreadCount: () => req<{ count: number }>("/notifications/unread-count"),
  markRead: (body: { ids?: number[]; all?: boolean }) => req<{ marked: number }>("/notifications/read", json("POST", body)),

  // модели и метки
  assets: (taskId: number) => req<Asset[]>(`/tasks/${taskId}/assets`),
  upload: (taskId: number, file: File, assetId?: number) => {
    const f = new FormData();
    f.append("file", file);
    if (assetId) f.append("asset_id", String(assetId));
    return req<Asset>(`/tasks/${taskId}/assets`, { method: "POST", body: f });
  },
  pins: (vid: number) => req<Pin[]>(`/asset-versions/${vid}/pins`),
  addPin: (vid: number, x: number, y: number, z: number, text: string, n?: [number, number, number] | null) =>
    req<Pin>(`/asset-versions/${vid}/pins`, json("POST", { x, y, z, text, nx: n?.[0] ?? null, ny: n?.[1] ?? null, nz: n?.[2] ?? null })),
  addReply: (pinId: number, text: string) => req<Pin>(`/pins/${pinId}/replies`, json("POST", { text })),
  resolvePin: (id: number, resolved: boolean) => req<Pin>(`/pins/${id}/resolve?resolved=${resolved}`, { method: "PATCH" }),
  modelBlob: (vid: number) => blobOf(`/asset-versions/${vid}/stream`, "Модель недоступна"),
  downloadBlob: (vid: number) => blobOf(`/asset-versions/${vid}/download`, "Скачивание недоступно"),
};
