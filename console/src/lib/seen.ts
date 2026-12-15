// 見たインシデント。案内の「新しいインシデント」の数(console/WORKFLOWS.md の L1)に使う。
// 置き場はこのブラウザの localStorage だけ(使えなければ、開いている間だけ覚える)。
const KEY = 'ra.seenIncidents';
let memory: Set<string> | null = null;

function load(): Set<string> | null {
  if (memory) return memory;
  try {
    const raw = localStorage.getItem(KEY);
    memory = raw ? new Set(JSON.parse(raw) as string[]) : null;
  } catch {
    memory = null;
  }
  return memory;
}

/** まだ見ていない ID。初めて使うときは、今ある分を全部見たことにする(初回に全部が新しく出ないように)。 */
export function unseen(ids: string[]): string[] {
  const s = load();
  if (s === null) {
    markSeen(ids);
    return [];
  }
  return ids.filter((id) => !s.has(id));
}

export function markSeen(ids: string[]): void {
  const s = load() ?? new Set<string>();
  ids.forEach((id) => s.add(id));
  memory = s;
  try {
    localStorage.setItem(KEY, JSON.stringify([...s].slice(-2000)));
  } catch {
    /* 覚えられないときは、開いている間だけ */
  }
  window.dispatchEvent(new Event('ra-seen'));
}
