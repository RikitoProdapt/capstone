// ライブ: ファイルが届くたびに、取り込み → 隠す → ストア → 検知 → アラーム → インシデントの出来事を1行ずつ流す。
// 「滞りなく流れている」ことを見る画面(判断はしない)。出すのはファイル名と件数だけで、加入者の値は流れに無い。
//
// - 上の流れ図: 6 段の箱。どの箱も同じ並び(名前 / 大きな数と単位 / 小さな数 / 直近 2 分の線 / 待ち)で、無い段も場所を
//   空けておき、高さと線の位置を揃える。ファイルの段の大きな数は行数、ファイル数は小さく下に。
// - 下のログは2列: 検査(検知・アラーム・インシデント)と取り込み(届いた・隠した・ストア)。取り込みは 1 秒に
//   何十行も流れるので、同じ列に置くと検査の行がすぐ押し流される。新しい行がいちばん上。
// - 色: 取り込みの3段は青の濃淡(先へ行くほど明るい)。検知は黄、アラームはオレンジ、インシデントは赤(本人の指示。
//   重さの順に暖かくなる)。段は名前と一緒に出す。遅れは色でなく破線と文で出す(黄は検知の色なので)。
// - 溜めない: 列ごとに最新 500 行まで。出来事は 1 秒 20 行までにならし、2 秒ぶんを超えたら段ごとに1行へ畳む。
//   止めている間は表示を動かさず、届いた分は別に持って再開したときに足す。API の側も最新 2,000 件しか持たない。
// - 利用者が下へ読みに行ったら自動で止め、ログの上の1行に「止めている」と届いた出来事の数を出す(見出しの Resume で戻す)。
// - 開いたままにする画面なので、切れたら続きからつなぎ直し、黙って止まった(流れ図が来ない)ときも見切ってつなぎ直す。
// - 動きを減らす設定では、粒・光・行の入りを動かさず、行は 1 秒ごとにまとめて足す。読み上げは 10 秒ごとに要約だけ。
import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import type { LiveEvent, LiveStage, LiveSummary } from '../api/types';
import { href, useApi } from '../lib/app';
import { controlLabel, formatCount } from '../lib/format';
import { PageHead } from '../components/bits';

type Lane = 'intake' | 'checks';
// files: ファイルの段(行数が大きな数、ファイル数が小さな数)。それ以外は件数が大きな数
const STAGES: { key: LiveStage; label: string; unit: string; lane: Lane; files?: boolean }[] = [
  { key: 'arrived', label: 'Received', unit: 'file', lane: 'intake', files: true },
  { key: 'masked', label: 'Masked', unit: 'file', lane: 'intake', files: true },
  { key: 'stored', label: 'Stored', unit: 'file', lane: 'intake', files: true },
  { key: 'detected', label: 'Findings', unit: 'finding', lane: 'checks' },
  { key: 'alarm', label: 'Alarms', unit: 'alarm', lane: 'checks' },
  { key: 'incident', label: 'Incidents', unit: 'incident', lane: 'checks' },
];
const plural = (n: number, unit: string) => (n === 1 ? unit : `${unit}s`);
// 暖色の箱を光らせるのは、その段の出来事が来てからこの間だけ(ずっと光ると「いま障害中」に見える)
const HOT_MS = 10_000;
// 線の横軸(2 分)
const WINDOW_MS = 120_000;
const DEF = Object.fromEntries(STAGES.map((s) => [s.key, s])) as Record<LiveStage, (typeof STAGES)[number]>;
// ログの札は短く
const TAG: Record<LiveStage, string> = { arrived: 'Received', masked: 'Masked', stored: 'Stored', detected: 'Finding', alarm: 'Alarm', incident: 'Incident' };
// 届いたファイルは1件ずつ出さず、この間隔で「N files received」の1行にまとめる(行の右はいつも空で、量が増えるだけなので)
const ARRIVED_EVERY_MS = 2000;
// 検査の段の大きな数(サーバーの summary.open)と、その言い方
const OPEN_KEY: Partial<Record<LiveStage, 'findings' | 'alarms' | 'incidents'>> = { detected: 'findings', alarm: 'alarms', incident: 'incidents' };
const OPEN_UNIT: Partial<Record<LiveStage, string>> = { detected: 'unresolved', alarm: 'open', incident: 'open' };
// 箱の待ちの行の言い方(その段の手前で待っている)
const WAIT_VERB: Partial<Record<LiveStage, string>> = { masked: 'mask', stored: 'store' };
// 畳んだ行の単位
const BATCH_UNIT: Record<LiveStage, string> = { arrived: 'files', masked: 'files', stored: 'files', detected: 'detections', alarm: 'alarms', incident: 'incidents' };
// 遅れの目安(この秒数を超えて待っているファイルがあれば、その段を遅れとして出す)
const SLOW_S: Partial<Record<LiveStage, number>> = { masked: 30, stored: 30 };
const KEEP = 500;
// 流れ図の線に残す数(2 秒ごとに来るので 2 分)
const HISTORY = 60;
const PER_SECOND = 20;
// 流れ図は 2 秒ごとに来る。これだけ何も来なければ、止まったとみなしてつなぎ直す
const STALL_MS = 15_000;
// 箱を光らせるのは、段ごとにこの間隔に1回まで(続けて光らせると点きっぱなしに見える)
const PULSE_MS = 2500;
const LANES: Lane[] = ['intake', 'checks'];

const emptyBy = <T,>(f: () => T) => Object.fromEntries(STAGES.map((s) => [s.key, f()])) as Record<LiveStage, T>;
const mapStages = <T,>(f: (k: LiveStage) => T) => Object.fromEntries(STAGES.map((s) => [s.key, f(s.key)])) as Record<LiveStage, T>;
const byLane = <T,>(f: () => T): Record<Lane, T> => ({ intake: f(), checks: f() });

type Tick = { t: number; n: number };
type Row = { key: string; event: LiveEvent } | { key: string; collapsed: number; stage: LiveStage; t: string };

export function LiveView() {
  const api = useApi();
  const [rows, setRows] = useState<Record<Lane, Row[]>>(() => byLane(() => []));
  const [summary, setSummary] = useState<LiveSummary | null>(null);
  const [lastSummaryAt, setLastSummaryAt] = useState<number | null>(null);
  const [connected, setConnected] = useState(true);
  const [paused, setPaused] = useState(false);
  // 止めている間に届いた出来事の数(列ごと)
  const [unseen, setUnseen] = useState<Record<Lane, number>>(() => byLane(() => 0));
  const arrivedBuf = useRef<LiveEvent[]>([]);
  const arrivedFlushed = useRef(0);
  const [spoken, setSpoken] = useState('');
  const [now, setNow] = useState(() => Date.now());
  // 流れ図の線(段ごとの大きな数を 2 秒ごとに、直近 HISTORY 個)
  const [hist, setHist] = useState<Record<LiveStage, number[]>>(() => emptyBy(() => []));
  // 段ごとに、光らせた回数(光の合図)と、最後に光らせた時刻
  const [pulse, setPulse] = useState<Record<LiveStage, number>>(() => emptyBy(() => 0));
  const pulsedAt = useRef<Record<LiveStage, number>>(emptyBy(() => 0));
  // 段ごとに、最後に行を足した時刻(暖色の箱を光らせる)
  const [lastAt, setLastAt] = useState<Record<LiveStage, number>>(() => emptyBy(() => 0));
  // 段ごとの最後の出来事の時刻(出来事そのものの時刻。ログの時刻と同じ物差し)
  const [lastEventT, setLastEventT] = useState<Record<LiveStage, number>>(() => emptyBy(() => 0));
  // サーバーの時計とこの画面の時計の差(流れ図の t から)。線の横位置をサーバーの時刻で描く
  const skew = useRef(0);
  // 検査の段の出来事の時刻(直近 2 分)。暖色の箱の線は、率ではなく出来事の刻みで描く(毎分数件の率は形にならない)
  const [ticks, setTicks] = useState<Record<LiveStage, Tick[]>>(() => emptyBy(() => []));
  const queue = useRef<Record<Lane, LiveEvent[]>>(byLane(() => []));
  // 止めている間に流した行(列ごとに最新 KEEP 行まで)。再開したら表示に足す
  const held = useRef<Record<Lane, Row[]>>(byLane(() => []));
  const lastSeq = useRef<number | null>(null);
  const pausedRef = useRef(false);
  pausedRef.current = paused;
  const logRefs = useRef<Record<Lane, HTMLOListElement | null>>(byLane(() => null));
  // 利用者が自分で動かしている間だけ真(行が増えたり古い行を捨てたりで位置が変わっても、止めない)
  const userScrolling = useRef(false);
  const summaryRef = useRef<LiveSummary | null>(null);
  summaryRef.current = summary;

  // 受ける: 切れたら 2 秒あけて、最後に受けた seq の続きからつなぎ直す。
  // 切れずに黙って止まった(流れ図が 2 秒ごとに来なくなった)ときも、STALL_MS で見切ってつなぎ直す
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
              setLastSummaryAt(Date.now());
              const st = Date.parse(o.t);
              if (!Number.isNaN(st)) skew.current = st - Date.now();
              setHist((h) => mapStages((k) => [...h[k], primary(o, k)?.value ?? 0].slice(-HISTORY)));
            }
            // つなぎ直しや二重のつなぎで同じ出来事が来ても、seq で1回だけにする
            else if (o.type === 'event' && (lastSeq.current === null || o.seq > lastSeq.current)) {
              lastSeq.current = o.seq;
              if (o.stage === 'arrived') arrivedBuf.current.push(o);
              else queue.current[DEF[o.stage].lane].push(o);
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

  // 流す: 列ごとに 1 秒 20 行までにならす。動きを減らす設定なら 1 秒ごとにまとめて
  useEffect(() => {
    const reduce = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const step = reduce ? 1000 : 1000 / PER_SECOND;
    const take = reduce ? PER_SECOND : 1;
    const id = setInterval(() => {
      const added: Partial<Record<Lane, Row[]>> = {};
      const lit = new Set<LiveStage>();
      // 届いたファイルを 1 行にまとめて足す
      let arrivedRow: Row | null = null;
      if (arrivedBuf.current.length && Date.now() - arrivedFlushed.current >= ARRIVED_EVERY_MS) {
        const a = arrivedBuf.current.splice(0);
        arrivedFlushed.current = Date.now();
        arrivedRow = { key: `a${a[0]!.seq}`, collapsed: a.length, stage: 'arrived', t: a[a.length - 1]!.t };
      }
      for (const lane of LANES) {
        const q = queue.current[lane];
        if (q.length === 0) continue;
        // (届いたファイルの行は下で足す)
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
        for (const x of out) lit.add('collapsed' in x ? x.stage : x.event.stage);
        added[lane] = out.reverse();
      }
      if (arrivedRow) added.intake = [...(added.intake ?? []), arrivedRow];
      if (lit.size) {
        const t = Date.now();
        if ([...lit].some((k) => DEF[k].lane === 'checks')) {
          // 光らせるかは画面に出した時刻で、線と「Last」は出来事の時刻で
          // 棒の高さは件数(検知は1回に何件もある。アラームとインシデントは1件)
          const evT: Partial<Record<LiveStage, Tick[]>> = {};
          for (const x of added.checks ?? []) {
            const k = 'collapsed' in x ? x.stage : x.event.stage;
            const v = Date.parse('collapsed' in x ? x.t : x.event.t);
            const n = 'collapsed' in x ? x.collapsed : x.event.stage === 'detected' ? (x.event.count ?? 1) : 1;
            if (!Number.isNaN(v)) (evT[k] ??= []).push({ t: v, n });
          }
          setLastAt((a) => mapStages((k) => (lit.has(k) && DEF[k].lane === 'checks' ? t : a[k])));
          setLastEventT((a) => mapStages((k) => (evT[k] ? Math.max(a[k], ...evT[k]!.map((x) => x.t)) : a[k])));
          const serverNow = t + skew.current;
          setTicks((tk) => mapStages((k) => (evT[k] ? [...tk[k].filter((x) => serverNow - x.t < WINDOW_MS), ...evT[k]!] : tk[k])));
        }
        // 光の合図は暖色の段だけ(取り込みは管の粒と線で動きが見える。光らせると選んだ枠に見える)
        const fire = [...lit].filter((k) => DEF[k].lane === 'checks' && t - pulsedAt.current[k] >= PULSE_MS);
        if (fire.length) {
          for (const k of fire) pulsedAt.current[k] = t;
          setPulse((p) => mapStages((k) => (fire.includes(k) ? p[k] + 1 : p[k])));
        }
      }
      const n = LANES.reduce((t, l) => t + (added[l]?.length ?? 0), 0);
      if (!n) return;
      if (pausedRef.current) {
        // 止めている間は、読んでいる行を動かさない(古い行を消すと、読んでいる所がずれる)
        for (const l of LANES) if (added[l]) held.current[l] = [...added[l]!, ...held.current[l]].slice(0, KEEP);
        // 数えるのは出来事の数(畳んだ行はその中の数)
        const count = (l: Lane) => (added[l] ?? []).reduce((s, x) => s + ('collapsed' in x ? x.collapsed : 1), 0);
        setUnseen((u) => ({ intake: u.intake + count('intake'), checks: u.checks + count('checks') }));
        return;
      }
      setRows((r) => ({
        intake: added.intake ? [...added.intake, ...r.intake].slice(0, KEEP) : r.intake,
        checks: added.checks ? [...added.checks, ...r.checks].slice(0, KEEP) : r.checks,
      }));
    }, step);
    return () => clearInterval(id);
  }, []);

  // 中身が見える範囲より長いときだけ、下の端を薄れさせる(短いときに最後の行が消えかけて見えないように)
  const [overflow, setOverflow] = useState<Record<Lane, boolean>>(() => byLane(() => false));
  useEffect(() => {
    const check = () =>
      setOverflow((o) => {
        const n = byLane(() => false);
        for (const l of LANES) {
          const el = logRefs.current[l];
          n[l] = !!el && el.scrollHeight > el.clientHeight + 1;
        }
        return n.intake === o.intake && n.checks === o.checks ? o : n;
      });
    check();
    if (typeof ResizeObserver !== 'function') return;
    const ro = new ResizeObserver(check);
    for (const l of LANES) if (logRefs.current[l]) ro.observe(logRefs.current[l]!);
    return () => ro.disconnect();
  }, [rows]);

  // 止めていなければ、いちばん上(最新)に付いていく
  useEffect(() => {
    if (paused) return;
    for (const l of LANES) {
      const el = logRefs.current[l];
      if (el) el.scrollTop = 0;
    }
  }, [rows, paused]);

  // 「何秒前に更新」と、10 秒ごとの読み上げ
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    const say = setInterval(() => {
      const s = summaryRef.current;
      if (!s) return;
      setSpoken(
        `Last minute: ${STAGES.map((x) => {
          const m = primary(s, x.key);
          return `${x.label} ${formatCount(m?.value ?? 0)} ${m?.unit.replace(' / min', '') ?? ''}`;
        }).join(', ')}`,
      );
    }, 10_000);
    return () => {
      clearInterval(id);
      clearInterval(say);
    };
  }, []);

  function onScroll(lane: Lane) {
    const el = logRefs.current[lane];
    if (!el || !userScrolling.current) return;
    if (el.scrollTop >= 24 && !paused) setPaused(true);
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
    held.current = byLane(() => []);
    setRows((r) => ({ intake: [...add.intake, ...r.intake].slice(0, KEEP), checks: [...add.checks, ...r.checks].slice(0, KEEP) }));
    setPaused(false);
    setUnseen(byLane(() => 0));
  }

  const unseenAll = unseen.intake + unseen.checks;
  const laneNote = (lane: Lane) =>
    paused ? (
      <span className="live-lane-note paused" role="status">
        <strong>Paused</strong>
        {` · ${formatCount(unseen[lane])} new`}
      </span>
    ) : (
      <span className="live-lane-note">Newest first</span>
    );
  const ago = lastSummaryAt === null ? null : Math.max(0, Math.round((now - lastSummaryAt) / 1000));
  const list = (lane: Lane, title: string, empty: string, aside?: ReactNode) => (
    <section className={`live-lane live-lane-${lane}`} aria-label={title}>
      <div className="live-lane-head">
        <h2 className="live-lane-title">{title}</h2>
        {aside}
      </div>
      <div className="live-lane-body">
        {rows[lane].length === 0 && <p className="live-empty">{empty}</p>}
        <ol
          className={`live-log${overflow[lane] ? ' overflowing' : ''}`}
          ref={(el) => {
            logRefs.current[lane] = el;
          }}
          onScroll={() => onScroll(lane)}
          onWheel={touch}
          onTouchStart={touch}
          onTouchEnd={release}
          onPointerDown={touch}
          onPointerUp={release}
          onKeyDown={touch}
          onKeyUp={release}
          onMouseLeave={release}
        >
          {rows[lane].map((r, i) => (
            <li key={r.key} className={`${rowClass(r)}${i === 0 ? '' : rowTime(rows[lane][i - 1]!) !== rowTime(r) ? ' new-time' : ' same-time'}`}>
              {'collapsed' in r ? <Collapsed n={r.collapsed} stage={r.stage} t={r.t} /> : <EventLine e={r.event} />}
            </li>
          ))}
        </ol>
      </div>
    </section>
  );

  return (
    <div className="live-page">
      <PageHead
        title="Live"
        right={
          <div className="head-actions">
            {/* つながっているか。つなぎ直している間も、同じ場所で切り替える */}
            <span className={`live-status${connected ? (ago !== null && ago > 5 ? ' late' : '') : ' off'}`} role="status">
              <span className="live-status-dot" aria-hidden="true" />
              {connected
                ? `${ago === null ? 'Connecting…' : ago <= 5 ? 'Streaming' : `Streaming · updated ${ago}s ago`}${paused ? ' · log paused' : ''}`
                : `Reconnecting…${ago === null ? '' : ` · last data ${ago}s ago`}`}
            </span>
            {/* 同じ場所・同じ幅で、Pause log と Resume を切り替える(止めている間に届いた数も出す) */}
            <button type="button" className={`btn live-pause quiet${paused ? ' on' : ''}`} onClick={paused ? resume : () => setPaused(true)}>
              {paused ? `Resume${unseenAll > 0 ? ` · ${formatCount(unseenAll)} new` : ''}` : 'Pause log'}
            </button>
          </div>
        }
      />
      <Flow summary={summary} hist={hist} pulse={pulse} stale={!connected} lastAt={lastAt} lastEventT={lastEventT} ticks={ticks} now={now} serverNow={now + skew.current} />
      <section className={`block live-log-block${connected ? '' : ' stale'}`} aria-label="Events">
        {/* 止めている間は、列の見出しの右(ふだんは Newest first)に、止めていることとその列に届いた数を出す。高さは変えない */}
        <div className={`live-lanes${paused ? ' paused' : ''}`}>
          {list('checks', 'Findings, alarms and incidents', 'No findings yet', laneNote('checks'))}
          {list('intake', 'Files', 'Waiting for the first files…', laneNote('intake'))}
        </div>
      </section>
      <p className="sr-only" aria-live="polite">
        {spoken}
      </p>
    </div>
  );
}

/** 箱の大きな数: ファイルの段は行数(API が rows_per_min を出していれば)、それ以外は件数 */
function primary(summary: LiveSummary | null, key: LiveStage): { value: number; unit: string } | null {
  const st = summary?.stages[key];
  if (!st) return null;
  const def = DEF[key];
  if (def.files && st.rows_per_min !== undefined) return { value: st.rows_per_min, unit: `${plural(st.rows_per_min, 'row')} / min` };
  return { value: st.per_min, unit: `${plural(st.per_min, def.unit)} / min` };
}

/** 大きな数: 1 万から上は短く(1.2M)。正確な値は title に(立ち上がりで書き方が跳ねないよう境目は低めに) */
const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });
export const bigNumber = (v: number) => (v >= 10_000 ? compact.format(v) : formatCount(v));

/** 6 段の流れ図: 毎分の量、直近 2 分の線、待っているファイル */
function Flow({
  summary,
  hist,
  pulse,
  stale,
  lastAt,
  lastEventT,
  ticks,
  now,
  serverNow,
}: {
  summary: LiveSummary | null;
  hist: Record<LiveStage, number[]>;
  pulse: Record<LiveStage, number>;
  stale: boolean;
  lastAt: Record<LiveStage, number>;
  lastEventT: Record<LiveStage, number>;
  ticks: Record<LiveStage, Tick[]>;
  now: number;
  serverNow: number;
}) {
  return (
    <section className={`block live-flow-block${stale ? ' stale' : ''}`} aria-label="Flow">
      {/* 量の種類ごとの見出し(取り込みは流量、検査はいまの未解決の数) */}
      <div className="live-groups" aria-hidden="true">
        <span className="live-group intake">Throughput · last 60 s</span>
        <span className="live-group checks">Unresolved now</span>
      </div>
      <ol className="live-flow">
        {STAGES.map((s, i) => {
          const st = summary?.stages[s.key];
          const main = primary(summary, s.key);
          const slow = !!st && SLOW_S[s.key] !== undefined && st.oldest_wait_s > SLOW_S[s.key]!;
          // 管の粒は、手前の段から流れてくる量に応じて速く流す(止まっている・つなぎ直している間は止める)
          const feed = i > 0 && !stale ? (summary?.stages[STAGES[i - 1]!.key]?.per_min ?? 0) : 0;
          // ファイルの段で大きな数が行数のときだけ、ファイル数を小さく出す
          const rows = !!s.files && st?.rows_per_min !== undefined;
          const sub = rows ? st!.per_min : null;
          // 暖色の段は、その段の出来事が来てから HOT_MS の間だけ光らせる
          const hot = s.lane === 'checks' && now - lastAt[s.key] < HOT_MS;
          // ファイルの段で行数が無い(Received。届いた時点の行数は API に無い)ときは、なぜ行数でないかを小さく書く
          const noRows = !!s.files && !!st && !rows;
          // 検査の段の大きな数は「いま解決していない数」(解決するまで減らない。率だと、起きた問題が勝手に消えたように見える)。
          // 新しく起きた分は、線の縦棒と下の行(直近 2 分)で見せる
          const recent = s.lane === 'checks' ? ticks[s.key].filter((x) => serverNow - x.t < WINDOW_MS).reduce((a, x) => a + x.n, 0) : 0;
          const openN = s.lane === 'checks' ? summary?.open?.[OPEN_KEY[s.key]!] : undefined;
          const big = s.lane === 'checks' ? (openN !== undefined ? { value: openN, unit: OPEN_UNIT[s.key]! } : null) : main;
          // 管の粒は、流れてくるもの(手前の段)の色で
          const from = i > 0 ? STAGES[i - 1]!.key : s.key;
          return (
            <li key={s.key} className={`st-${s.key}${slow ? ' slow' : ''}${hot ? ' hot' : ''}`}>
              {i > 0 && (
                <span className={`live-pipe st-${from}${feed > 0 ? ' on' : ''}`} style={{ '--dur': `${pipeSeconds(feed)}s` } as CSSProperties} aria-hidden="true" />
              )}
              {pulse[s.key] > 0 && <span key={pulse[s.key]} className="live-pulse" aria-hidden="true" />}
              <span className="live-flow-name">
                <span className="live-dot" aria-hidden="true" />
                <span className="live-flow-label">{s.label}</span>
                {slow && <span className="live-slow">Slow</span>}
              </span>
              <span className="num live-flow-count" title={big ? `${formatCount(big.value)} ${big.unit}` : undefined}>
                {big ? bigNumber(big.value) : '—'}
              </span>
              {/* Received だけ物差しがファイル数(行数は Masked から)。単位の字で見分ける */}
              <span className="live-flow-unit">
                {s.lane === 'checks' ? (
                  OPEN_UNIT[s.key]
                ) : (
                  (big?.unit ?? (s.files && s.key !== 'arrived' ? 'rows / min' : `${s.unit}s / min`))
                )}
              </span>
              {/* 無いときも行を空けておく(箱の高さと線の位置を揃える) */}
              <span className="live-flow-sub">
                {sub !== null && (
                  <>
                    <span className="num">{formatCount(sub)}</span> {plural(sub, 'file')} / min
                  </>
                )}
                {noRows && (
                  <span className="live-hint" title="Row counts start at Masked (the row count is not known when a file arrives)">
                    Rows at Masked
                  </span>
                )}
                {s.lane === 'checks' && lastEventT[s.key] > 0 && (
                  <>
                    {/* いちばん狭い幅でも入る言い方に(箱の中では語の途中で切らない) */}
                    Latest <span className="num">{clock(new Date(lastEventT[s.key]).toISOString())}</span>
                  </>
                )}
              </span>
              {s.lane === 'checks' ? <Ticks at={ticks[s.key]} now={serverNow} /> : <Spark values={hist[s.key]} />}
              <span className="live-flow-wait">
                {/* 検査の段は、直近 2 分に新しく起きた数。取り込みの段は待ち(0 でも出す) */}
                {s.lane === 'checks' && (
                  <>
                    +{formatCount(recent)} new in 2 min
                  </>
                )}
                {/* 待ちは、その段の手前で待っているファイル(Received には手前の待ちが無い) */}
                {st && s.key === 'arrived' && (
                  <span className="live-hint" title="Files are received here; there is no queue before this stage">
                    No queue
                  </span>
                )}
                {st && s.lane === 'intake' && s.key !== 'arrived' && st.waiting === 0 && (
                  <span title={`No files waiting to ${WAIT_VERB[s.key]}`}>0 waiting</span>
                )}
                {st &&
                  s.key !== 'arrived' &&
                  st.waiting > 0 &&
                  (() => {
                    // 言い方はどの幅でも同じで、切らない: 件数と、右寄せのいちばん古い待ち(説明は title)
                    const w = (
                      <span className="live-wait" title={`${formatCount(st.waiting)} files waiting to ${WAIT_VERB[s.key]}; the oldest has waited ${formatCount(st.oldest_wait_s)} s`}>
                        <span>{formatCount(st.waiting)} waiting</span>
                        <span className="live-wait-age">
                          <span className="live-age-word">oldest</span>
                          <svg className="live-clock" viewBox="0 0 12 12" aria-hidden="true">
                            <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.3" />
                            <path d="M6 3.2V6l1.8 1.2" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
                          </svg>
                          ≤{formatCount(st.oldest_wait_s)} s
                        </span>
                      </span>
                    );
                    return slow ? <strong>{w}</strong> : w;
                  })()}
              </span>
            </li>
          );
        })}
      </ol>
      {/* 補足は箱の下に弱く(見出しより先に目に入らないように) */}
      <p className="live-flow-note">
        <span>{stale ? <strong>Reconnecting… numbers are from the last update</strong> : 'Lines and ticks: last 2 min · times UTC'}</span>
        {/* デモ用: 通信会社の側の操作ページ(流量、障害を起こす)。製品の画面ではないので、隅に小さく(deploy/docker/Caddyfile の /carrier) */}
        <a className="live-foot" href="/carrier/" target="_blank" rel="noopener noreferrer">
          Test sender
        </a>
      </p>
    </section>
  );
}

/** 直近 2 分の線(数は大きな数で読む。線は動きの形だけ) */
function Spark({ values }: { values: number[] }) {
  const id = useId();
  const W = 120;
  const H = 28;
  // 底の線は幅いっぱいにいつも引く(開いた直後で点が少なくても、箱が欠けて見えないように)
  const base = <line className="base" x1="0" y1={H - 1} x2={W} y2={H - 1} />;
  if (values.length < 2)
    return (
      <svg className="live-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
        {base}
      </svg>
    );
  const max = Math.max(...values, 1);
  // 横軸は 2 分ぶんで固定。新しい点が右から入り、足りない左側は描かない
  const step = W / (HISTORY - 1);
  const x = (i: number) => W - (values.length - 1 - i) * step;
  const pts = values.map((v, i) => `${x(i).toFixed(1)},${(H - 2 - (v / max) * (H - 4)).toFixed(1)}`);
  return (
    <svg className="live-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--st)" stopOpacity="0.2" />
          <stop offset="1" stopColor="var(--st)" stopOpacity="0" />
        </linearGradient>
      </defs>
      {base}
      <line className="grid" x1={W / 2} y1={4} x2={W / 2} y2={H - 1} />
      <polygon points={`${x(0).toFixed(1)},${H} ${pts.join(' ')} ${W},${H}`} fill={`url(#${id})`} />
      <polyline className="line" points={pts.join(' ')} />
    </svg>
  );
}

/** 検査の段の線: 直近 2 分の出来事を、時刻の位置に短い縦棒で打つ(右がいま) */
function Ticks({ at, now }: { at: Tick[]; now: number }) {
  const W = 120;
  const H = 28;
  const shown = at.filter((x) => now - x.t < WINDOW_MS);
  const maxN = Math.max(1, ...shown.map((x) => x.n));
  return (
    <svg className="live-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
      <line className="base" x1="0" y1={H - 1} x2={W} y2={H - 1} />
      {/* 1 分ごとの薄い目盛り(何も無い時間も「静かだった」と読めるように) */}
      <line className="grid" x1={W / 2} y1={4} x2={W / 2} y2={H - 1} />
      {shown.map((x, i) => {
        const px = W - ((now - x.t) / WINDOW_MS) * W;
        // 高さは件数に比例(いちばん多い出来事を上まで)。1 件でも見える高さは残す
        const y = H - 3 - Math.max(0.3, x.n / maxN) * (H - 8);
        return <line key={i} className={`tick${i === shown.length - 1 ? ' last' : ''}`} x1={px} y1={H - 3} x2={px} y2={y} />;
      })}
    </svg>
  );
}

const pipeSeconds = (perMin: number) => Math.min(3, Math.max(0.35, 60 / Math.max(perMin, 1)));

// 同じ時刻(秒)のまとまりの境目に線を引くため
const rowTime = (r: Row) => clock('collapsed' in r ? r.t : r.event.t);

function rowClass(r: Row): string {
  if ('collapsed' in r) return `st-${r.stage} batch`;
  const e = r.event;
  const loud = e.stage === 'incident' || (e.stage === 'alarm' && e.state !== 'cleared');
  return `st-${e.stage}${loud ? ' loud' : ''}`;
}

/** 時刻(UTC)。今日でなければ日付も付ける(過去の分を流すと、取り込みの時刻だけ過去になる) */
export const clock = (t: string, now = new Date()) => {
  const d = new Date(t);
  if (Number.isNaN(d.getTime())) return '';
  const iso = d.toISOString();
  const time = iso.slice(11, 19);
  return iso.slice(0, 10) === now.toISOString().slice(0, 10) ? time : `${iso.slice(5, 10)} ${time}`;
};

/** ログの1行: 時刻 / 段 / 対象 / 件数か状態(右寄せ)。列は全部の行で揃える */
function Cells({ t, stage, subject, count, state }: { t: string; stage: LiveStage; subject: ReactNode; count?: ReactNode; state?: string }) {
  return (
    <>
      <span className="num live-time">{clock(t)}</span>
      <span className="live-stage" title={TAG[stage]}>
        <span className="live-dot" aria-hidden="true" />
        <span className="live-stage-text">{TAG[stage]}</span>
      </span>
      <span className="live-subject">{subject}</span>
      <span className="num live-count">{state ? <span className="live-state-tag">{state}</span> : count}</span>
    </>
  );
}

function Collapsed({ n, stage, t }: { n: number; stage: LiveStage; t: string }) {
  // 表示を間引いただけ(処理はまとめていない)なので、そう読める言い方に
  // 件数は件数の列に、本文はそれが何かだけ(札と同じことを繰り返さない)
  // まとめの行は本文に書く(件数の列は行数の列なので、ファイル数は入れない)
  if (stage === 'arrived') return <Cells t={t} stage={stage} subject={<span className="live-batch">{`${formatCount(n)} ${plural(n, 'file')} arrived`}</span>} />;
  return <Cells t={t} stage={stage} subject={<span className="live-batch">{`${formatCount(n)} more ${BATCH_UNIT[stage]}`}</span>} />;
}

function EventLine({ e }: { e: LiveEvent }) {
  // ファイル名: どの行にも同じ頭(USG_med-)は外す。装置と通し番号は残し、足りなければ間の日付を省く。元の名前は title に
  const file = (f: string | null | undefined) => {
    if (!f) return null;
    const short = f.replace(/^USG_med-/, '');
    // 装置 _ 日付 _ 通し番号 .拡張子。狭い幅では日付と拡張子を外す(どの行もほぼ同じなので)
    const m = /^(.*?)_(\d{8})_(.*?)(\.[a-z]+)?$/.exec(short);
    return (
      <span className="mono live-file" title={f}>
        {m ? (
          <>
            <span className="live-file-tail">{m[1]}</span>
            <span className="live-file-head live-file-date">_{m[2]}</span>
            <span className="live-file-tail">_{m[3]}</span>
            {m[4] && <span className="live-file-tail live-file-ext">{m[4]}</span>}
          </>
        ) : (
          <span className="live-file-head">{short}</span>
        )}
      </span>
    );
  };
  switch (e.stage) {
    case 'arrived':
      return <Cells t={e.t} stage={e.stage} subject={file(e.file)} count={<span className="live-none">—</span>} />;
    case 'masked':
      return (
        <Cells
          t={e.t}
          stage={e.stage}
          subject={
            <span className="live-subject-row">
              {file(e.file)}
              {(e.rejected ?? 0) > 0 && (
                <span className="live-rejected" title={`${formatCount(e.rejected ?? 0)} ${plural(e.rejected ?? 0, 'row')} rejected`}>
                  <svg className="live-warn-icon" viewBox="0 0 16 16" aria-hidden="true">
                    <path d="M8 1.5 15 14H1z" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
                    <path d="M8 6v3.6M8 11.6v.4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  </svg>
                  {formatCount(e.rejected ?? 0)} rejected
                </span>
              )}
            </span>
          }
          count={
            <span className="live-dim">
              {formatCount(e.count ?? 0)} {plural(e.count ?? 0, 'row')}
            </span>
          }
        />
      );
    case 'stored':
      // 全部入ったときは行数だけ。足りないときだけ「何行中」を出して目立たせる
      return (
        <Cells
          t={e.t}
          stage={e.stage}
          subject={file(e.file)}
          count={
            e.expected !== undefined && e.count !== e.expected ? (
              <strong>
                {formatCount(e.count ?? 0)} of {formatCount(e.expected)} rows
              </strong>
            ) : (
              <span className="live-dim">
                {formatCount(e.count ?? 0)} {plural(e.count ?? 0, 'row')}
              </span>
            )
          }
        />
      );
    case 'detected':
      // どのファイルからかは右の列(Files)にあるので、ここでは出さない(題に入れておく)
      return (
        <Cells
          t={e.t}
          stage={e.stage}
          subject={<span title={e.file ?? undefined}>{controlLabel(e.control ?? '')}</span>}
          count={`${formatCount(e.count ?? 0)} ${plural(e.count ?? 0, 'finding')}`}
        />
      );
    case 'alarm':
      return <Cells t={e.t} stage={e.stage} subject={controlLabel(e.control ?? '')} state={e.state === 'cleared' ? 'Cleared' : 'Raised'} />;
    case 'incident':
      return (
        <Cells
          t={e.t}
          stage={e.stage}
          subject={
            // ID と題を2段に(題は1行で切る。途中のハイフンで折り返さない)
            <span className="live-incident" title={[e.incident_id, e.title].filter(Boolean).join(' · ')}>
              {e.incident_id && (
                <a className="mono" href={href('incidents', e.incident_id)}>
                  {e.incident_id}
                </a>
              )}
              {e.title && <span className="live-title">{e.title}</span>}
            </span>
          }
          state="Open"
        />
      );
  }
}
