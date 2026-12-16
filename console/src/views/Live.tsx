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
  { key: 'detected', label: 'Detected', unit: 'finding', lane: 'checks' },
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
const TAG: Record<LiveStage, string> = { arrived: 'Received', masked: 'Masked', stored: 'Stored', detected: 'Detected', alarm: 'Alarm', incident: 'Incident' };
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

type Row = { key: string; event: LiveEvent } | { key: string; collapsed: number; stage: LiveStage; t: string };

export function LiveView() {
  const api = useApi();
  const [rows, setRows] = useState<Record<Lane, Row[]>>(() => byLane(() => []));
  const [summary, setSummary] = useState<LiveSummary | null>(null);
  const [lastSummaryAt, setLastSummaryAt] = useState<number | null>(null);
  const [connected, setConnected] = useState(true);
  const [paused, setPaused] = useState(false);
  const [unseen, setUnseen] = useState(0);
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
  const [ticks, setTicks] = useState<Record<LiveStage, number[]>>(() => emptyBy(() => []));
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
              queue.current[DEF[o.stage].lane].push(o);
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
      for (const lane of LANES) {
        const q = queue.current[lane];
        if (q.length === 0) continue;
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
      if (lit.size) {
        const t = Date.now();
        if ([...lit].some((k) => DEF[k].lane === 'checks')) {
          // 光らせるかは画面に出した時刻で、線と「Last」は出来事の時刻で
          const evT: Partial<Record<LiveStage, number[]>> = {};
          for (const x of added.checks ?? []) {
            const k = 'collapsed' in x ? x.stage : x.event.stage;
            const v = Date.parse('collapsed' in x ? x.t : x.event.t);
            if (!Number.isNaN(v)) (evT[k] ??= []).push(v);
          }
          setLastAt((a) => mapStages((k) => (lit.has(k) && DEF[k].lane === 'checks' ? t : a[k])));
          setLastEventT((a) => mapStages((k) => (evT[k] ? Math.max(a[k], ...evT[k]!) : a[k])));
          const serverNow = t + skew.current;
          setTicks((tk) => mapStages((k) => (evT[k] ? [...tk[k].filter((x) => serverNow - x < WINDOW_MS), ...evT[k]!] : tk[k])));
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
        const events = LANES.reduce((t, l) => t + (added[l] ?? []).reduce((s, x) => s + ('collapsed' in x ? x.collapsed : 1), 0), 0);
        setUnseen((u) => u + events);
        return;
      }
      setRows((r) => ({
        intake: added.intake ? [...added.intake, ...r.intake].slice(0, KEEP) : r.intake,
        checks: added.checks ? [...added.checks, ...r.checks].slice(0, KEEP) : r.checks,
      }));
    }, step);
    return () => clearInterval(id);
  }, []);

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
    setUnseen(0);
  }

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
          className="live-log"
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
            <li key={r.key} className={`${rowClass(r)}${i > 0 && rowTime(rows[lane][i - 1]!) !== rowTime(r) ? ' new-time' : ''}`}>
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
            <span className={`live-status${connected ? '' : ' off'}`} role="status">
              <span className="live-status-dot" aria-hidden="true" />
              {connected ? (ago === null ? 'Connecting…' : ago <= 5 ? 'Streaming' : `Streaming · updated ${ago}s ago`) : `Reconnecting…${ago === null ? '' : ` · last data ${ago}s ago`}`}
            </span>
            {/* 同じ場所・同じ幅で、Pause log と Resume を切り替える(止めている間に届いた数も出す) */}
            <button type="button" className={`btn live-pause${paused ? ' primary' : ''}`} onClick={paused ? resume : () => setPaused(true)}>
              {paused ? `Resume${unseen > 0 ? ` · ${formatCount(unseen)} new` : ''}` : 'Pause log'}
            </button>
          </div>
        }
      />
      <Flow summary={summary} hist={hist} pulse={pulse} stale={!connected} lastAt={lastAt} lastEventT={lastEventT} ticks={ticks} now={now} serverNow={now + skew.current} />
      <section className={`block live-log-block${connected ? '' : ' stale'}`} aria-label="Events">
        {/* ログの上の1行(いつも同じ高さ): ふだんは並びと時刻の注。止めている間は、止めていることと届いた数 */}
        <div className={`live-log-head${paused ? ' paused' : ''}`} role="status">
          {paused ? (
            <>
              <span>
                <strong>Log paused</strong>
                {unseen > 0 && ` — ${formatCount(unseen)} new ${plural(unseen, 'event')}`}
              </span>
              <button type="button" className="btn small-btn" onClick={resume}>
                Resume
              </button>
            </>
          ) : (
            <>
              <span>Newest first</span>
              {/* デモ用: 通信会社の側の操作ページ(流量、障害を起こす)。製品の画面ではないので、隅に小さく(deploy/docker/Caddyfile の /carrier) */}
              <a className="live-foot" href="/carrier/" target="_blank" rel="noopener noreferrer">
                Test sender
              </a>
            </>
          )}
        </div>
        <div className="live-lanes">
          {list('checks', 'Findings, alarms and incidents', 'No findings yet')}
          {list('intake', 'Files', 'Waiting for the first files…')}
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

/** 大きな数: 10 万から上は短く(1.2M)。正確な値は title に */
const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });
export const bigNumber = (v: number) => (v >= 100_000 ? compact.format(v) : formatCount(v));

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
  ticks: Record<LiveStage, number[]>;
  now: number;
  serverNow: number;
}) {
  return (
    <section className={`block live-flow-block${stale ? ' stale' : ''}`} aria-label="Flow">
      <p className="live-flow-note">
        {stale ? <strong>Reconnecting… numbers are from the last update</strong> : 'Rates over the last 60 s · lines show the last 2 min · times UTC'}
      </p>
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
          return (
            <li key={s.key} className={`st-${s.key}${slow ? ' slow' : ''}${hot ? ' hot' : ''}`}>
              {i > 0 && <span className={`live-pipe${feed > 0 ? ' on' : ''}`} style={{ '--dur': `${pipeSeconds(feed)}s` } as CSSProperties} aria-hidden="true" />}
              {pulse[s.key] > 0 && <span key={pulse[s.key]} className="live-pulse" aria-hidden="true" />}
              <span className="live-flow-name">
                <span className="live-dot" aria-hidden="true" />
                {s.label}
              </span>
              {slow && <span className="live-slow">Slow</span>}
              <span className="num live-flow-count" title={main ? `${formatCount(main.value)} ${main.unit}` : undefined}>
                {main ? bigNumber(main.value) : '—'}
              </span>
              <span className="live-flow-unit">{main?.unit ?? (s.files && s.key !== 'arrived' ? 'rows / min' : `${s.unit}s / min`)}</span>
              {/* 無いときも行を空けておく(箱の高さと線の位置を揃える) */}
              <span className="live-flow-sub">
                {sub !== null && (
                  <>
                    <span className="num">{formatCount(sub)}</span> {plural(sub, 'file')} / min
                  </>
                )}
                {noRows && <span className="live-hint">Rows at Masked</span>}
                {s.lane === 'checks' && lastEventT[s.key] > 0 && (
                  <>
                    <span className="live-last-label">Last event </span>
                    <span className="num">{clock(new Date(lastEventT[s.key]).toISOString())}</span>
                  </>
                )}
              </span>
              {s.lane === 'checks' ? <Ticks at={ticks[s.key]} now={serverNow} /> : <Spark values={hist[s.key]} />}
              <span className="live-flow-wait">
                {/* 待ちは取り込みの段でいつも出す(0 でも)。検査の段には待ちが無い */}
                {st && s.lane === 'intake' && st.waiting === 0 && '0 waiting'}
                {st &&
                  st.waiting > 0 &&
                  (() => {
                    const w = (
                      <>
                        {formatCount(st.waiting)} waiting · <span className="live-wait-old">oldest </span>
                        {formatCount(st.oldest_wait_s)}s
                      </>
                    );
                    return slow ? <strong>{w}</strong> : w;
                  })()}
              </span>
            </li>
          );
        })}
      </ol>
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
      <polygon points={`${x(0).toFixed(1)},${H} ${pts.join(' ')} ${W},${H}`} fill={`url(#${id})`} />
      <polyline className="line" points={pts.join(' ')} />
    </svg>
  );
}

/** 検査の段の線: 直近 2 分の出来事を、時刻の位置に短い縦棒で打つ(右がいま) */
function Ticks({ at, now }: { at: number[]; now: number }) {
  const W = 120;
  const H = 28;
  return (
    <svg className="live-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
      <line className="base" x1="0" y1={H - 1} x2={W} y2={H - 1} />
      {at
        .filter((x) => now - x < WINDOW_MS)
        .map((x, i) => {
          const px = W - ((now - x) / WINDOW_MS) * W;
          return <line key={i} className="tick" x1={px} y1={H - 2} x2={px} y2={8} />;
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
      <span className="live-stage">
        <span className="live-dot" aria-hidden="true" />
        {TAG[stage]}
      </span>
      <span className="live-subject">{subject}</span>
      <span className="num live-count">{state ? <span className="live-state-tag">{state}</span> : count}</span>
    </>
  );
}

function Collapsed({ n, stage, t }: { n: number; stage: LiveStage; t: string }) {
  // 表示を間引いただけ(処理はまとめていない)なので、そう読める言い方に
  return <Cells t={t} stage={stage} subject={<span className="live-batch">{`${formatCount(n)} more ${BATCH_UNIT[stage]} not listed`}</span>} />;
}

function EventLine({ e }: { e: LiveEvent }) {
  // ファイル名: どの行にも同じ頭(USG_med-)は外し、足りなければ中ほどを省く(区別に要る通し番号と拡張子は残す)。
  // 元の名前は title に
  const file = (f: string | null | undefined) => {
    if (!f) return null;
    const short = f.replace(/^USG_med-/, '');
    return (
      <span className="mono live-file" title={f}>
        <span className="live-file-head">{short.slice(0, -14)}</span>
        <span className="live-file-tail">{short.slice(-14)}</span>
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
          subject={file(e.file)}
          count={
            <>
              {(e.rejected ?? 0) > 0 && <span className="live-rejected">{formatCount(e.rejected ?? 0)} rejected · </span>}
              {formatCount(e.count ?? 0)} {plural(e.count ?? 0, 'row')}
            </>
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
              `${formatCount(e.count ?? 0)} ${plural(e.count ?? 0, 'row')}`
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
      return <Cells t={e.t} stage={e.stage} subject={controlLabel(e.control ?? '')} state={e.state === 'cleared' ? 'Cleared' : undefined} />;
    case 'incident':
      return (
        <Cells
          t={e.t}
          stage={e.stage}
          subject={
            <>
              {e.incident_id && (
                <a className="mono" href={href('incidents', e.incident_id)}>
                  {e.incident_id}
                </a>
              )}
              {e.title && <span className="live-title"> {e.title}</span>}
            </>
          }
        />
      );
  }
}
