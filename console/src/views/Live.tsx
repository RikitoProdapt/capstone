// ライブ: ファイルが届くたびに、取り込み → 隠す → ストア → 検知 → アラーム → インシデントの出来事を1行ずつ流す。
// 「滞りなく流れている」ことを見る画面(判断はしない)。出すのはファイル名と件数だけで、加入者の値は流れに無い。
//
// - 出来事は塊で届く(取り込みは 10 秒、検査は 60 秒ごと)。1 秒 20 行までにならして流し、溜まりすぎたら古い分を段ごとに1行へまとめる
//   (まとめても、どの段が流れているかは見える)。
// - 並びは届いた順(seq)。時刻は出来事の時刻で、取り込みは「置かれた時刻」なので、過去の分を流すと日付が付く。
// - 溜めない: 画面に残す行は最新 500 行まで(古い行から消す)。止めている間は表示を動かさず、届いた分は別に
//   最新 500 行まで持ち、再開したときに足す。受けたがまだ流していない出来事も、2 秒ぶんを超えたらまとめの行に畳む。
//   API の側も、出来事は最新 2,000 件しか持たない(racopilot.api.live)。
// - 利用者が上へ巻き戻したら自動で止め、「N new · Jump to latest」を出す。
// - 動きを減らす設定のときは、1 秒ごとにまとめて足す。
// - 読み上げは行ごとにはせず、流れ図の件数を 10 秒ごとに読む。
import { useEffect, useRef, useState } from 'react';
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
const KEEP = 500;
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
            if (o.type === 'summary') setSummary(o);
            // つなぎ直しや二重のつなぎで同じ出来事が来ても、seq で1回だけにする
            else if (o.type === 'event' && (lastSeq.current === null || o.seq > lastSeq.current)) {
              lastSeq.current = o.seq;
              queue.current.push(o);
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
      if (pausedRef.current) {
        // 止めている間は、読んでいる行を動かさない(古い行を消すと、読んでいる所がずれる)
        held.current = [...held.current, ...out].slice(-KEEP);
        setUnseen((n) => n + out.length);
        return;
      }
      setRows((r) => [...r, ...out].slice(-KEEP));
    }, step);
    return () => clearInterval(id);
  }, []);

  // 止めていなければ、いちばん下(最新)に付いていく
  useEffect(() => {
    const el = logRef.current;
    if (el && !paused) el.scrollTop = el.scrollHeight;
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
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
    if (!atBottom && !paused) setPaused(true);
  }
  // 利用者の操作(ホイール、指、スクロールバー、キー)の間だけ、巻き戻しとみなす
  const touch = () => {
    userScrolling.current = true;
  };
  const release = () => {
    userScrolling.current = false;
  };

  function resume() {
    const add = held.current;
    held.current = [];
    if (add.length) setRows((r) => [...r, ...add].slice(-KEEP));
    setPaused(false);
    setUnseen(0);
  }

  return (
    <>
      <PageHead
        title="Live"
        right={
          <div className="head-actions">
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
      <Flow summary={summary} />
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
            <li key={r.key}>{'collapsed' in r ? <Collapsed n={r.collapsed} stage={r.stage} t={r.t} /> : <EventLine e={r.event} />}</li>
          ))}
        </ol>
      </section>
      <p className="sr-only" aria-live="polite">
        {spoken}
      </p>
    </>
  );
}

/** 6 段の流れ図: 直近 1 分の件数と、待っているファイル。遅れている段だけ注意の色 */
function Flow({ summary }: { summary: LiveSummary | null }) {
  return (
    <section className="block" aria-label="Flow">
      <ol className="live-flow">
        {STAGES.map((s) => {
          const st = summary?.stages[s.key];
          const slow = st && SLOW_S[s.key] !== undefined && st.oldest_wait_s > SLOW_S[s.key]!;
          return (
            <li key={s.key} className={slow ? 'slow' : undefined}>
              <span className="live-flow-name">{s.label}</span>
              <span className="num live-flow-count">{st ? formatCount(st.per_min) : '—'}</span>
              <span className="dim small">{s.unit} / min</span>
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
      {/* 段は色で分けない(業務の区分)。インシデントができたときだけ、進行中の青 */}
      <span className={`tag live-stage${e.stage === 'incident' ? ' active' : ''}`}>{LABEL[e.stage]}</span>
      <span className="live-body">{body}</span>
    </>
  );
}
