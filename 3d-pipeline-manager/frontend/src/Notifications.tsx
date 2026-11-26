import { Note } from "./api";

// Сервер отдаёт время в UTC; без указания пояса считаем его UTC
const ago = (iso: string) => {
  const t = new Date(/Z$|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z");
  const s = (Date.now() - t.getTime()) / 1000;
  if (s < 60) return "только что";
  if (s < 3600) return `${Math.floor(s / 60)} мин назад`;
  if (s < 86400) return `${Math.floor(s / 3600)} ч назад`;
  return t.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
};

export default function Notifications({ items, onOpen, onReadAll, onClose }: {
  items: Note[]; onOpen: (n: Note) => void; onReadAll: () => void; onClose: () => void;
}) {
  return (
    <div className="panel" role="dialog" aria-label="Уведомления">
      <header>
        <h2>Уведомления</h2>
        <button className="link" onClick={onClose}>Закрыть</button>
      </header>
      {items.some((n) => !n.read) && <button className="link" style={{ justifySelf: "start" }} onClick={onReadAll}>Отметить все прочитанными</button>}
      {items.length === 0 ? <p className="muted">Пока ничего нового.</p> : (
        <ul className="note-list">
          {items.map((n) => (
            <li key={n.id} className={n.read ? "note" : "note unread"} onClick={() => onOpen(n)}>
              <div>
                <p>{n.text}</p>
                <p className="muted">{n.project_name ? `${n.project_name} · ` : ""}{ago(n.created_at)}</p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
