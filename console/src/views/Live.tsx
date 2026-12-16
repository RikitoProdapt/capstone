// ライブ: ファイルが届くたびに、取り込み → 隠す → ストア → 検知 → アラーム → インシデントの出来事を1行ずつ流す。
// 「滞りなく流れている」ことを見る画面(判断はしない)。出すのはファイル名と件数だけで、加入者の値は流れに無い。
//
// - 出来事は塊で届く(取り込みは 10 秒、検査は 60 秒ごと)。1 秒 20 行までにならして流し、溜まりすぎたら古い分を段ごとに1行へまとめる
//   (まとめても、どの段が流れているかは見える)。
// - 並びは届いた順(seq)。時刻は出来事の時刻で、取り込みは「置かれた時刻」なので、過去の分を流すと日付が付く。
// - 溜めない: 画面に残す行は最新 500 行まで(古い行から消す)。止めている間は表示を動かさず、届いた分は別に
//   最新 500 行まで持ち、再開したときに足す。受けたがまだ流していない出来事も、2 秒ぶんを超えたらまとめの行に畳む。
//   API の側も、出来事は最新 2,000 件しか持たない(racopilot.api.live)。
// - 新しい行がいちばん上(開いたまま眺める画面なので、目を動かさずに最新が見える)。
// - 利用者が下へ読みに行ったら自動で止め、「N new · Jump to latest」を出す。
// - 動きを減らす設定のときは、1 秒ごとにまとめて足す。
// - 読み上げは行ごとにはせず、流れ図の件数を 10 秒ごとに読む。
// - 色: 取り込みの3段(届いた→隠した→ストア)は順のある段なので青の1色の濃淡(先へ行くほど明るい)。
//   検知は注意の黄、アラームは警報の赤、インシデントは進行中の青(光らせる)。どれも段の名前と一緒に出す。
// - 段のあいだの管に、流れている量に応じた速さで粒が流れる。段に行が足されると、その段が光る。
//   流れ図には直近 2 分の流量の線(2 秒ごと)と、開いてからの合計。動きを減らす設定では動かさない。
import { useEffect, useRef, useState, type CSSProperties } from 'react';
import type { LiveEvent, LiveStage, LiveSummary } from '../api/types';
import { href, useApi } from '../lib/app';
import { controlLabel, formatCount } from '../lib/format';
import { PageHead } from '../components/bits';

const STAGES: { key: LiveStage; label: string; unit: string }[] = [
  { key: 'arrived', label: 'Received', unit: 'files' },
  { key: 'masked', label: 'Masked', unit: 'files' },
  { key: 'stored', label: 'Stored', unit: 'files' },
  { key: 'detected', label: 'Detected', unit: 'findings' },
  { key: 'alarm', label: 'Alarm', unit: 'alarms' },
  { key: 'incident', label: 'Incident', unit: 'incidents' },
];
const LABEL = Object.fromEntries(STAGES.map((s) => [s.key, s.label])) as Record<LiveStage, string>;
// 遅れの目安(この秒数を超えて待っているファイルがあれば、その段を注意の色に)
const SLOW_S: Partial<Record<LiveStage, number>> = { masked: 30, stored: 30 };
type RowStage = 'masked' | 'stored';
const sumRows = (w: { stage: RowStage; n: number }[], st: RowStage) => w.reduce((t, x) => (x.stage === st ? t + x.n : t), 0);
const KEEP = 500;
// 流れ図の線に残す数(2 秒ごとに来るので 2 分)
const HISTORY = 60;
const emptyBy = <T,>(f: () => T) => Object.fromEntries(STAGES.map((s) => [s.key, f()])) as Record<LiveStage, T>;
const mapStages = <T,>(f: (k: LiveStage) => T) => Object.fromEntries(STAGES.map((s) => [s.key, f(s.key)])) as Record<LiveStage, T>;
const PER_SECOND = 20;
// 流れ図は 2 秒ごとに来る。これだけ何も来なければ、止まったとみなしてつなぎ直す
const STALL_MS = 15_000;

type Row = { key: string; event: LiveEvent } | { key: string; collapsed: number; stage: LiveStage; t: string };

export function LiveView() {
  const api = useApi();
  const [rows, setRows] = useState<Row[]>([]);
  const [summary, setSummary] = useState<LiveSummary | null>(null);
  const [connected, setConnected] = useState(true);
  const [paused, setPaused] = useState(false);
  const [unseen, setUnseen] = useState(0);
  const [spoken, setSpoken] = useState('');
  // 流れ図の線(段ごとの per_min を 2 秒ごとに、直近 HISTORY 個)
  const [hist, setHist] = useState<Record<LiveStage, number[]>>(() => emptyBy(() => []));
  // 開いてからの合計(受けた時点で数え、流れ図が来るたびに画面へ)。検知は件数で数える
  const totals = useRef<Record<LiveStage, number>>(emptyBy(() => 0));
  const [shownTotals, setShownTotals] = useState<Record<LiveStage, number>>(() => emptyBy(() => 0));
  // 行数(ファイルの中の記録の数)。隠した・ストアに入った出来事の件数から数える(届いた時点では件数が分からない)
  const rowTotals = useRef<Record<RowStage, number>>({ masked: 0, stored: 0 });
  const rowWindow = useRef<{ at: number; stage: RowStage; n: number }[]>([]);
  const [rows60, setRows60] = useState<Record<RowStage, number>>({ masked: 0, stored: 0 });
  const [shownRows, setShownRows] = useState<Record<RowStage, number>>({ masked: 0, stored: 0 });
  // 段ごとに、行を足した回数(光らせる合図)
  const [pulse, setPulse] = useState<Record<LiveStage, number>>(() => emptyBy(() => 0));
  const queue = useRef<LiveEvent[]>([]);
  // 止めている間に流した行(最新 KEEP 行まで)。再開したら表示に足す
  const held = useRef<Row[]>([]);
  const lastSeq = useRef<number | null>(null);
  const pausedRef = useRef(false);
  pausedRef.current = paused;
  const logRef = useRef<HTMLOListElement>(null);
  // 利用者が自分で動かしている間だけ真(行が増えたり古い行を捨てたりで位置が変わっても、止めない)
  const userScrolling = useRef(false);
  const summaryRef = useRef<LiveSummary | null>(null);
  summaryRef.current = summary;

  // 受ける: 切れたら 2 秒あけて、最後に受けた seq の続きからつなぎ直す。
  // 開いたままにする画面なので、切れずに黙って止まった(流れ図が 2 秒ごとに来なくなった)ときも、
  // STALL_MS で見切ってつなぎ直す
  useEffect(() => {
    let ctl = new AbortController();
    let stopped = false;
    let lastLine = Date.now();
    const watchdog = setInterval(() => {
      if (Date.now() - lastLine > STALL_MS) ctl.abort();
    }, 5000);
    const run = async () => {
      while (!stopped) {
        ctl = new AbortController();
        lastLine = Date.now();
        try {
          setConnected(true);
          await api.liveStream(lastSeq.current, (line) => {
            lastLine = Date.now();
            const o = line as LiveEvent | LiveSummary;
            if (o.type === 'summary') {
              setSummary(o);
              setHist((h) => mapStages((k) => [...h[k], o.stages[k]?.per_min ?? 0].slice(-HISTORY)));
              setShownTotals({ ...totals.current });
              const now = Date.now();
              const w = rowWindow.current;
              while (w.length && now - w[0]!.at > 60_000) w.shift();
              setRows60({ masked: sumRows(w, 'masked'), stored: sumRows(w, 'stored') });
              setShownRows({ ...rowTotals.current });
            }
            // つなぎ直しや二重のつなぎで同じ出来事が来ても、seq で1回だけにする
            else if (o.type === 'event' && (lastSeq.current === null || o.seq > lastSeq.current)) {
              lastSeq.current = o.seq;
              queue.current.push(o);
              if (!(o.stage === 'alarm' && o.state === 'cleared')) totals.current[o.stage] += o.stage === 'detected' ? (o.count ?? 0) : 1;
              if ((o.stage === 'masked' || o.stage === 'stored') && o.count) {
                rowTotals.current[o.stage] += o.count;
                rowWindow.current.push({ at: Date.now(), stage: o.stage, n: o.count });
              }
            }
          }, ctl.signal);
        } catch {
          // 切れた・見切った・API が落ちた: どれも下でつなぎ直す(画面を閉じたときは stopped で抜ける)
        }
        if (stopped) return;
        setConnected(false);
        await new Promise((r) => setTimeout(r, 2000));
      }
    };
    void run();
    return () => {
      stopped = true;
      clearInterval(watchdog);
      ctl.abort();
    };
  }, [api]);

  // 流す: 1 秒 20 行までにならす。動きを減らす設定なら 1 秒ごとにまとめて
  useEffect(() => {
    const reduce = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const step = reduce ? 1000 : 1000 / PER_SECOND;
    const take = reduce ? PER_SECOND : 1;
    const id = setInterval(() => {
      const q = queue.current;
      if (q.length === 0) return;
      const out: Row[] = [];
      // 2 秒ぶんより溜まったら、古い分を段ごとに1行へまとめて追いつく
      if (q.length > PER_SECOND * 2) {
        const drop = q.splice(0, q.length - PER_SECOND);
        for (const s of STAGES) {
          const of = drop.filter((e) => e.stage === s.key);
          if (of.length) out.push({ key: `c${of[0]!.seq}`, collapsed: of.length, stage: s.key, t: of[of.length - 1]!.t });
        }
      }
      for (const e of q.splice(0, take)) out.push({ key: `e${e.seq}`, event: e });
      const lit = new Set(out.map((x) => ('collapsed' in x ? x.stage : x.event.stage)));
      setPulse((p) => mapStages((k) => (lit.has(k) ? p[k] + 1 : p[k])));
      if (pausedRef.current) {
        // 止めている間は、読んでいる行を動かさない(古い行を消すと、読んでいる所がずれる)
        held.current = [...out.reverse(), ...held.current].slice(0, KEEP);
        setUnseen((n) => n + out.length);
        return;
      }
      setRows((r) => [...out.reverse(), ...r].slice(0, KEEP));
    }, step);
    return () => clearInterval(id);
  }, []);

  // 止めていなければ、いちばん上(最新)に付いていく
  useEffect(() => {
    const el = logRef.current;
    if (el && !paused) el.scrollTop = 0;
  }, [rows, paused]);

  // 読み上げは 10 秒ごとに要約だけ
  useEffect(() => {
    const id = setInterval(() => {
      const s = summaryRef.current;
      if (s) setSpoken(`Last minute: ${STAGES.map((x) => `${formatCount(s.stages[x.key]?.per_min ?? 0)} ${x.label.toLowerCase()}`).join(', ')}`);
    }, 10_000);
    return () => clearInterval(id);
  }, []);

  function onScroll() {
    const el = logRef.current;
    if (!el || !userScrolling.current) return;
    const atTop = el.scrollTop < 24;
    if (!atTop && !paused) setPaused(true);
  }
  // 利用者の操作(ホイール、指、スクロールバー、キー)の間だけ、読みに行ったとみなす
  const touch = () => {
    userScrolling.current = true;
  };
  const release = () => {
    userScrolling.current = false;
  };

  function resume() {
    const add = held.current;
    held.current = [];
    if (add.length) setRows((r) => [...add, ...r].slice(0, KEEP));
    setPaused(false);
    setUnseen(0);
  }

  return (
    <>
      <PageHead
        title="Live"
        right={
          <div className="head-actions">
            {/* デモ用: 通信会社の側の操作ページ(流量、障害を起こす)。製品の画面ではないので目立たせない(deploy/docker/Caddyfile の /carrier) */}
            <a className="small dim live-carrier" href="/carrier/" target="_blank" rel="noopener noreferrer">
              Test sender
            </a>
            {!connected && (
              <span className="tag warn" role="status">
                Reconnecting…
              </span>
            )}
            {paused ? (
              <button type="button" className="btn" onClick={resume}>
                {unseen > 0 ? `${formatCount(unseen)} new · Jump to latest` : 'Resume'}
              </button>
            ) : (
              <button type="button" className="btn" onClick={() => setPaused(true)}>
                Pause
              </button>
            )}
          </div>
        }
      />
      <Hero rows={shownRows.stored} rowsPerMin={rows60.stored} files={shownTotals.stored} findings={shownTotals.detected} alarms={shownTotals.alarm} />
      <Flow summary={summary} hist={hist} totals={shownTotals} pulse={pulse} rows60={rows60} />
      <section className="block live-log-block" aria-label="Events">
        <ol
          className="live-log"
          ref={logRef}
          onScroll={onScroll}
          onWheel={touch}
          onTouchStart={touch}
          onTouchEnd={release}
          onPointerDown={touch}
          onPointerUp={release}
          onKeyDown={touch}
          onKeyUp={release}
          onMouseLeave={release}
        >
          {rows.map((r) => (
            <li key={r.key} className={rowClass(r)}>
              {'collapsed' in r ? <Collapsed n={r.collapsed} stage={r.stage} t={r.t} /> : <EventLine e={r.event} />}
            </li>
          ))}
        </ol>
      </section>
      <p className="sr-only" aria-live="polite">
        {spoken}
      </p>
    </>
  );
}

/** 6 段の流れ図: 直近 1 分の件数、直近 2 分の線、開いてからの合計、待っているファイル。遅れている段だけ注意の色 */
function Flow({
  summary,
  hist,
  totals,
  pulse,
  rows60,
}: {
  summary: LiveSummary | null;
  hist: Record<LiveStage, number[]>;
  totals: Record<LiveStage, number>;
  pulse: Record<LiveStage, number>;
  rows60: Record<RowStage, number>;
}) {
  return (
    <section className="block live-flow-block" aria-label="Flow">
      <ol className="live-flow">
        {STAGES.map((s, i) => {
          const st = summary?.stages[s.key];
          const slow = st && SLOW_S[s.key] !== undefined && st.oldest_wait_s > SLOW_S[s.key]!;
          // 管の粒は、手前の段から流れてくる量に応じて速く流す(止まっていれば止める)
          const feed = i > 0 ? (summary?.stages[STAGES[i - 1]!.key]?.per_min ?? 0) : 0;
          return (
            <li key={s.key} className={`st-${s.key}${slow ? ' slow' : ''}`}>
              {i > 0 && <span className={`live-pipe${feed > 0 ? ' on' : ''}`} style={{ '--dur': `${pipeSeconds(feed)}s` } as CSSProperties} aria-hidden="true" />}
              <span key={pulse[s.key]} className={pulse[s.key] ? 'live-pulse' : undefined} aria-hidden="true" />
              <span className="live-flow-name">
                <span className="live-dot" aria-hidden="true" />
                {s.label}
              </span>
              <span className="num live-flow-count">{st ? formatCount(st.per_min) : '—'}</span>
              <span className="dim small">{s.unit} / min</span>
              {(s.key === 'masked' || s.key === 'stored') && (
                <span className="small live-rows">
                  <span className="num">{formatCount(rows60[s.key])}</span> <span className="dim">rows / min</span>
                </span>
              )}
              <Spark values={hist[s.key]} />
              <span className="small live-total">
                <span className="dim">Since opened</span> <span className="num">{formatCount(totals[s.key])}</span>
              </span>
              {st && st.waiting > 0 && (
                <span className={`small ${slow ? 'warn-text' : 'dim'}`}>
                  {formatCount(st.waiting)} waiting · oldest {formatCount(st.oldest_wait_s)}s
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

/**
 * いちばん上の大きな数: 開いてから処理した行数(ストアに入った記録)が、数を刻みながら増えていく。
 * 数は 2 秒ごとに届くので、その間を 1.8 秒かけて数え上げる(動きを減らす設定では、すぐその数にする)。
 */
function Hero({ rows, rowsPerMin, files, findings, alarms }: { rows: number; rowsPerMin: number; files: number; findings: number; alarms: number }) {
  const shown = useTicker(rows);
  return (
    <section className="block live-hero" aria-label="Since opened">
      <div className="live-hero-main">
        <span className="live-hero-label">Records processed</span>
        <span className="num live-hero-count">{formatCount(Math.round(shown))}</span>
        <span className="dim small">since this page was opened</span>
      </div>
      <dl className="live-hero-stats">
        <div>
          <dt>Records / s</dt>
          <dd className="num">{formatCount(Math.round(rowsPerMin / 60))}</dd>
        </div>
        <div>
          <dt>Files</dt>
          <dd className="num">{formatCount(files)}</dd>
        </div>
        <div className="st-detected">
          <dt>Findings</dt>
          <dd className="num">{formatCount(findings)}</dd>
        </div>
        <div className="st-alarm">
          <dt>Alarms</dt>
          <dd className="num">{formatCount(alarms)}</dd>
        </div>
      </dl>
    </section>
  );
}

function useTicker(target: number): number {
  const [value, setValue] = useState(target);
  const from = useRef(target);
  const shown = useRef(target);
  shown.current = value;
  useEffect(() => {
    const reduce = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduce || typeof requestAnimationFrame !== 'function') {
      setValue(target);
      return;
    }
    from.current = shown.current;
    const start = performance.now();
    let id = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - start) / 1800);
      setValue(from.current + (target - from.current) * k);
      if (k < 1) id = requestAnimationFrame(step);
    };
    id = requestAnimationFrame(step);
    return () => cancelAnimationFrame(id);
  }, [target]);
  return value;
}

/** 直近 2 分の流量の線(数は横の大きな数字で読む。線は動きの形だけ) */
function Spark({ values }: { values: number[] }) {
  const W = 120;
  const H = 28;
  if (values.length < 2) return <svg className="live-spark" viewBox={`0 0 ${W} ${H}`} aria-hidden="true" />;
  const max = Math.max(...values, 1);
  // 開いた直後で点が少なくても、幅いっぱいに描く
  const x = (i: number) => (i / (values.length - 1)) * W;
  const pts = values.map((v, i) => `${x(i).toFixed(1)},${(H - 2 - (v / max) * (H - 4)).toFixed(1)}`);
  return (
    <svg className="live-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
      <polygon className="area" points={`0,${H} ${pts.join(' ')} ${W},${H}`} />
      <polyline className="line" points={pts.join(' ')} />
    </svg>
  );
}

const pipeSeconds = (perMin: number) => Math.min(3, Math.max(0.35, 60 / Math.max(perMin, 1)));

function rowClass(r: Row): string {
  if ('collapsed' in r) return `st-${r.stage}`;
  const e = r.event;
  const loud = e.stage === 'incident' || (e.stage === 'alarm' && e.state !== 'cleared');
  return `st-${e.stage}${loud ? ' loud' : ''}`;
}

/** 時刻(UTC)。今日でなければ日付も付ける(過去の分を流すと、取り込みの時刻だけ過去になる) */
export const clock = (t: string, now = new Date()) => {
  const d = new Date(t);
  if (Number.isNaN(d.getTime())) return '';
  const iso = d.toISOString();
  const time = iso.slice(11, 21);
  return iso.slice(0, 10) === now.toISOString().slice(0, 10) ? time : `${iso.slice(5, 10)} ${time}`;
};

function Collapsed({ n, stage, t }: { n: number; stage: LiveStage; t: string }) {
  return (
    <>
      <span className="num live-time">{clock(t)}</span>
      <span className="tag live-stage">{LABEL[stage]}</span>
      <span className="dim">+{formatCount(n)} more</span>
    </>
  );
}

function EventLine({ e }: { e: LiveEvent }) {
  const file = e.file ? (
    <span className="mono live-file" title={e.file}>
      {e.file}
    </span>
  ) : null;
  let body;
  switch (e.stage) {
    case 'arrived':
      body = file;
      break;
    case 'masked':
      body = (
        <>
          {file}
          <span className="num">{formatCount(e.count ?? 0)} rows</span>
          {(e.rejected ?? 0) > 0 && <span className="tag warn">{formatCount(e.rejected ?? 0)} rejected</span>}
        </>
      );
      break;
    case 'stored':
      body = (
        <>
          {file}
          <span className="num">
            {formatCount(e.count ?? 0)} / {formatCount(e.expected ?? e.count ?? 0)}
          </span>
        </>
      );
      break;
    case 'detected':
      body = (
        <>
          <span>{controlLabel(e.control ?? '')}</span>
          <span className="num">{formatCount(e.count ?? 0)} findings</span>
          {file && <span className="dim small">from</span>}
          {file}
        </>
      );
      break;
    case 'alarm':
      body = (
        <>
          <span>{e.state === 'cleared' ? 'Cleared' : 'Opened'}</span>
          <span>{controlLabel(e.control ?? '')}</span>
        </>
      );
      break;
    case 'incident':
      body = (
        <>
          {e.incident_id && (
            <a className="mono" href={href('incidents', e.incident_id)}>
              {e.incident_id}
            </a>
          )}
          {e.title && <span>{e.title}</span>}
        </>
      );
      break;
  }
  return (
    <>
      <span className="num live-time">{clock(e.t)}</span>
      <span className="tag live-stage">{LABEL[e.stage]}</span>
      <span className="live-body">{body}</span>
    </>
  );
}
