import { Board, Dep } from "./api";

// Дошёл ли предшественник до этапа, которого ждёт зависимость (по умолчанию до последнего).
// Задача в этапе согласования с запросом доработки не считается дошедшей.
export function isSatisfied(board: Board, dep: Dep): boolean {
  const pred = board.tasks.find((t) => t.id === dep.depends_on_id);
  if (!pred) return true;
  const idx = new Map(board.stages.map((s, i) => [s.id, i]));
  const last = board.stages.length - 1;
  const need = dep.until_stage_id != null ? idx.get(dep.until_stage_id) ?? last : last;
  const approval = board.stages.find((s) => s.is_approval)?.id;
  return (idx.get(pred.stage_id) ?? 0) >= need && !(pred.approval_status === "changes" && pred.stage_id === approval);
}
