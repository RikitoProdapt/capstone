// 全件をたどる一覧。最初のページを出し、続きは「Load more」で足す。全件は CSV に書き出す
// (課題文の復旧の訓練の「影響を受けた全員を特定する」。console/WORKFLOWS.md の D3・P2)。
import { useEffect, useState, type ReactNode } from 'react';
import type { Page } from '../api/types';
import { formatCount } from '../lib/format';
import { InlineError, Loading } from './bits';

const PAGE = 500;
const EXPORT_PAGE = 5000;

export function PagedList<T>({
  load,
  columns,
  row,
  csv,
  filename,
  exportable = true,
  exportLoad,
}: {
  load: (after: string | null, limit: number, signal?: AbortSignal) => Promise<Page<T>>;
  /** 書き出しは別の読み方でたどるとき(例: 画面は額の順、書き出しは抜けの出ないトークンの順)。 */
  exportLoad?: (after: string | null, limit: number, signal?: AbortSignal) => Promise<Page<T>>;
  columns: { label: string; right?: boolean }[];
  row: (item: T) => ReactNode;
  /** CSV の見出しと1行。 */
  csv: { header: string[]; line: (item: T) => (string | number)[] };
  filename: string;
  /** 書き出しをほかの場所(例: 失敗の帯)が持つときは false。 */
  exportable?: boolean;
}) {
  const [items, setItems] = useState<T[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [exporting, setExporting] = useState<number | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    load(null, PAGE, ac.signal)
      .then((p) => {
        setItems(p.items);
        setTotal(p.total);
        setNext(p.next_after);
      })
      .catch((e) => !ac.signal.aborted && setError(e))
      .finally(() => !ac.signal.aborted && setBusy(false));
    return () => ac.abort();
    // 読み方(load)は呼ぶ側で固定。開き直すときは key を変える
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function more() {
    setBusy(true);
    try {
      const p = await load(next, PAGE);
      setItems((x) => [...x, ...p.items]);
      setNext(p.next_after);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  /** 全件を大きいページでたどり、CSV にして保存する。 */
  async function exportAll() {
    setExporting(0);
    setError(null);
    try {
      await exportCsv(exportLoad ?? load, csv, filename, setExporting);
    } catch (e) {
      setError(e);
    } finally {
      setExporting(null);
    }
  }

  if (busy && items.length === 0 && !error) return <Loading />;
  return (
    <div className="paged">
      <div className="paged-head">
        <span className="dim small num">
          {formatCount(items.length)} of {formatCount(total)}
        </span>
        {exportable && (
          <button type="button" className="btn" disabled={exporting !== null || !total} onClick={() => void exportAll()}>
            {exporting === null ? 'Export CSV' : `Exporting ${formatCount(exporting)}`}
          </button>
        )}
      </div>
      {error ? <InlineError error={error} /> : null}
      <div className="scroll-box">
        <table className="rows">
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c.label} scope="col" className={c.right ? 'r' : undefined}>
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>{items.map(row)}</tbody>
        </table>
      </div>
      {next && (
        <button type="button" className="btn quiet" disabled={busy} onClick={() => void more()}>
          {busy ? 'Loading' : 'Load more'}
        </button>
      )}
    </div>
  );
}

/** CSV の1つの値。カンマ・引用符・改行があれば引用符で囲む。 */
function cell(v: string | number): string {
  const s = String(v);
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}


/** 全件を大きいページでたどり、CSV にして保存する(一覧を開かずに書き出すときにも使う)。 */
export async function exportCsv<T>(
  load: (after: string | null, limit: number, signal?: AbortSignal) => Promise<Page<T>>,
  csv: { header: string[]; line: (item: T) => (string | number)[] },
  filename: string,
  progress?: (n: number) => void,
): Promise<void> {
  const lines = [csv.header.join(',')];
  let after: string | null = null;
  do {
    const p: Page<T> = await load(after, EXPORT_PAGE);
    p.items.forEach((it) => lines.push(csv.line(it).map(cell).join(',')));
    progress?.(lines.length - 1);
    after = p.next_after;
  } while (after);
  const url = URL.createObjectURL(new Blob([lines.join('\n') + '\n'], { type: 'text/csv' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
