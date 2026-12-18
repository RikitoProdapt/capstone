"""ライブの画面(console の Live)に流す出来事。ファイルが届いてから、隠され、ストアに入り、検知・アラーム・インシデントに
なるまでを、1つずつ出来事にする。形は docs/reference/contracts.md の「ライブの出来事」。

読むのは隠した後の列だけ(ra.file、ra.reject、ra.loaded、ra.finding、ra.alarm)と、業務のストアのインシデント。
番号を隠す前の列(op.*)は読まない。画面に出すのは、ファイル名・件数・検査の名前・ID だけ。

- `Feed`: 状態だけを持つ(Kafka も DB も知らない)。テストは記録を直接渡す。
- `Hub`: Kafka と業務のストアを読み、`Feed` に渡す裏の糸。最初に画面がつないだときに起きる。読むのは起きた後の分だけ
  (読み終えた位置は記録しない。画面に出すのは「いま」なので、起き直したら今から)。

出来事の時刻 `t`: arrived はファイルが inbox に置かれた時刻。ほかは、その段の結果が下流に見えた時刻(この糸が読んだ時刻)。
隠す段と検査の段は、チェックポイント(取り込み 10 秒、検査 60 秒)ごとに結果を確定させるので、その間隔で塊になって届く。
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

log = logging.getLogger(__name__)

STAGES = ("arrived", "masked", "stored", "detected", "alarm", "incident")
TOPICS = ("ra.file", "ra.reject", "ra.loaded", "ra.finding", "ra.alarm")
MASK_HOLD_S = 2.0      # ファイルの終わり(TRAILER)を見てから、はじいた行(ra.reject。別の列)が届くのを待つ時間
# ストアに入り終えたかは、ra.loaded の合計がファイルの件数に届いたかだけで決める。足りないまま止まったファイルは、
# 流れ図の stored の待ち(oldest_wait_s が伸び続ける)で分かる。「足りない」とは言わない: loader は4つで区画を分けて読み、
# 区画ごとに進み方が違うので、待つ時間でも、後のファイルが先に入り終えたことでも、取りこぼしとは決められない
# (手元で、どちらの決め方でも取りこぼしの無いファイルを大量に「足りない」とした。2026-12-16)
WINDOW_S = 60.0        # 流れ図の per_min の幅
KEEP_EVENTS = 2000     # つなぎ直したときに続きから送れる数
KEEP_FILES = 5000      # 追っているファイルの数の上限(古いものから忘れる)
KEEP_IDS = 50000       # 出したアラーム・インシデントの ID を覚えておく数
OPEN_S = 5.0           # いま解決していない数を数え直す間隔
INCIDENT_LAG_S = 60.0  # インシデントの created_at(取引を始めた時刻)を遡って読む幅


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class _Bounded(OrderedDict):
    """入れた順に覚え、上限を超えたら古いものから忘れる集合。"""

    def __init__(self, limit: int):
        super().__init__()
        self.limit = limit

    def add(self, key: Any) -> bool:
        """新しく覚えたら True。"""
        if key in self:
            return False
        self[key] = True
        if len(self) > self.limit:
            self.popitem(last=False)
        return True


class Feed:
    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.cond = threading.Condition()
        self.seq = 0
        self.events: deque[dict[str, Any]] = deque(maxlen=KEEP_EVENTS)
        self.files: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.recent: dict[str, deque[tuple[float, int, int]]] = {s: deque() for s in STAGES}   # (時刻, 数, 行)
        self.open: dict[str, int] | None = None        # いま解決していない数(Hub が業務のストアから数えて入れる)
        self.findings: dict[tuple[str, str | None], int] = {}
        self.opened = _Bounded(KEEP_IDS)
        self.cleared = _Bounded(KEEP_IDS)

    # --- 記録を受ける(呼ぶ側は cond を持たずに呼んでよい) ---

    def on_record(self, topic: str, rec: dict[str, Any]) -> None:
        with self.cond:
            if topic == "ra.file":
                self._file_event(rec)
            elif topic == "ra.reject":
                name = rec.get("source_file")
                if name:
                    f = self._file(name)
                    if not f.get("masked"):            # 隠した結果を出した後に届いた分は数えない(出した件数と食い違うため)
                        f["rejected"] = f.get("rejected", 0) + 1
            elif topic == "ra.loaded":
                name = rec.get("source_file")
                if name:
                    f = self._file(name)
                    f["stored"] = f.get("stored", 0) + int(rec.get("count") or 0)
                    f["progress"] = self.clock()
                    self._maybe_stored(name, f)
            elif topic == "ra.finding":
                if (rec.get("detail") or {}).get("status") == "open":
                    key = (str(rec.get("control")), (rec.get("dims") or {}).get("source_file"))
                    self.findings[key] = self.findings.get(key, 0) + 1
            elif topic == "ra.alarm":
                self._alarm(rec)

    def on_incident(self, incident_id: str, title: str) -> None:
        with self.cond:
            self._emit("incident", iso(self.clock()), incident_id=incident_id, title=title)

    def _file(self, name: str) -> dict[str, Any]:
        f = self.files.get(name)
        if f is None:
            f = self.files[name] = {}
            while len(self.files) > KEEP_FILES:
                self.files.popitem(last=False)
        return f

    def _file_event(self, rec: dict[str, Any]) -> None:
        name, kind = rec.get("source_file"), rec.get("kind")
        if not name:
            return
        f = self._file(name)
        now = self.clock()
        if not f.get("arrived") and kind in ("HEADER", "TRAILER"):
            # 起きた時にファイルの途中だったものは、終わりの印から「届いた」を出す(届いた時刻は印に書いてある)。
            # 起きる前にストアに入った分は数えていないので、入り終えたか分からない(partial。stored の待ちに入れない)
            f["arrived"] = now
            f["partial"] = kind == "TRAILER"
            self._emit("arrived", rec.get("arrived_at") or iso(now), file=name, count=None)
        if kind == "TRAILER" and "trailer" not in f:
            f["trailer"] = now
            f["count"] = int(rec.get("arrived_count") or 0)
            # 届いた行: 送り手がファイルの終わりに書いた件数(declared_count)。届いた時点では分からないので、終わりの印で数える。
            # masked の行(実際に読めた行)との差が、送ったはずで届かなかった行
            declared = rec.get("declared_count")
            self.recent["arrived"].append((now, 0, int(declared if declared is not None else f["count"])))

    def _alarm(self, rec: dict[str, Any]) -> None:
        alarm_id, status = rec.get("alarm_id"), rec.get("status")
        if not alarm_id:
            return
        t = rec.get("updated_at") or iso(self.clock())
        # 同じアラームは件数が増えるたびに出し直される。開いた最初の1回(最初の検知 = 更新)だけを「開いた」にする
        if status == "open" and rec.get("first_detected_at") == rec.get("updated_at") and self.opened.add(alarm_id):
            self._emit("alarm", t, alarm_id=alarm_id, control=rec.get("control"), state="opened")
        elif status == "cleared" and self.cleared.add(alarm_id):
            self._emit("alarm", t, alarm_id=alarm_id, control=rec.get("control"), state="cleared")

    def _maybe_stored(self, name: str, f: dict[str, Any]) -> None:
        if not f.get("masked") or f.get("stored_done"):
            return
        if f.get("stored", 0) >= f["expected"]:
            f["stored_done"] = True
            # 読み直しで同じ件数が2回届くことがある。ファイルの件数を超えては出さない
            self._emit("stored", iso(self.clock()), file=name, count=f["expected"], expected=f["expected"])

    def _emit(self, stage: str, t: str, **fields: Any) -> None:
        self.seq += 1
        self.events.append({"type": "event", "seq": self.seq, "t": t, "stage": stage, **fields})
        weight = fields.get("count") if stage == "detected" else 1
        rows = fields.get("count") if stage in ("masked", "stored") else 0
        self.recent[stage].append((self.clock(), int(weight or 0), int(rows or 0)))
        self.cond.notify_all()

    # --- 時間で進める(裏の糸が 1 秒ごとに呼ぶ) ---

    def tick(self) -> None:
        with self.cond:
            now = self.clock()
            for name, f in self.files.items():
                if "trailer" in f and not f.get("masked") and now - f["trailer"] >= MASK_HOLD_S:
                    f["masked"] = now
                    rejected = f.get("rejected", 0)
                    f["expected"] = max(f["count"] - rejected, 0)
                    self._emit("masked", iso(f["trailer"]), file=name, count=f["count"], rejected=rejected)
                    self._maybe_stored(name, f)
            for (control, file), n in self.findings.items():
                self._emit("detected", iso(now), control=control, file=file, count=n)
            self.findings.clear()
            for q in self.recent.values():
                while q and now - q[0][0] > WINDOW_S:
                    q.popleft()

    def summary(self) -> dict[str, Any]:
        with self.cond:
            now = self.clock()
            waiting: dict[str, list[float]] = {"masked": [], "stored": []}
            for f in self.files.values():
                if f.get("arrived") and not f.get("masked"):
                    waiting["masked"].append(f["arrived"])
                elif f.get("masked") and not f.get("stored_done") and not f.get("partial"):
                    waiting["stored"].append(f["masked"])
            stages = {}
            for s in STAGES:
                since = waiting.get(s, [])
                stages[s] = {"per_min": sum(w for _, w, _ in self.recent[s]), "waiting": len(since),
                             "oldest_wait_s": round(now - min(since), 1) if since else 0}
                if s in ("arrived", "masked", "stored"):
                    stages[s]["rows_per_min"] = sum(r for _, _, r in self.recent[s])
            out = {"type": "summary", "t": iso(now), "stages": stages}
            if self.open is not None:
                out["open"] = self.open
            return out

    def set_open(self, counts: dict[str, int]) -> None:
        with self.cond:
            self.open = counts

    # --- 画面に送る ---

    def since(self, after: int | None) -> list[dict[str, Any]]:
        """`after` より後の出来事。`after` が無いか、手元に無いほど古ければ、今から(空)。"""
        with self.cond:
            return self._since(after)

    def _since(self, after: int | None) -> list[dict[str, Any]]:
        if after is None or not self.events or after < self.events[0]["seq"] - 1:
            return []
        return [e for e in self.events if e["seq"] > after]

    def stream(self, after: int | None, summary_every: float = 2.0,
               stop: threading.Event | None = None) -> Iterator[str]:
        """1行1 JSON。最初に流れ図と、`after` の続き。そのあと出来事が来るたびに送り、流れ図は `summary_every` 秒ごとに混ぜる。"""
        with self.cond:
            backlog = self._since(after)
            last = backlog[-1]["seq"] if backlog else self.seq
        yield json.dumps(self.summary(), ensure_ascii=False) + "\n"
        for e in backlog:
            yield json.dumps(e, ensure_ascii=False) + "\n"
        next_summary = time.monotonic() + summary_every
        while stop is None or not stop.is_set():
            with self.cond:
                self.cond.wait_for(lambda last=last: self.seq > last, timeout=max(0.0, next_summary - time.monotonic()))
                new = [e for e in self.events if e["seq"] > last]
            for e in new:
                last = e["seq"]
                yield json.dumps(e, ensure_ascii=False) + "\n"
            if time.monotonic() >= next_summary:
                next_summary = time.monotonic() + summary_every
                yield json.dumps(self.summary(), ensure_ascii=False) + "\n"


class Hub:
    """Kafka と業務のストアを読んで `Feed` を進める裏の糸。最初に `start` されたときに起きる。"""

    def __init__(self, bootstrap: str, pool: Any):
        self.bootstrap, self.pool = bootstrap, pool
        self.feed = Feed()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._sleep = time.sleep

    def start(self) -> Feed:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="live-feed", daemon=True)
                self._thread.start()
        return self.feed

    def _run(self) -> None:
        """落ちても起き直す。Kafka の無い所(画面の確かめ用の環境)では失敗が続くので、間隔を 5 秒から 60 秒まで延ばし、
        記録は失敗が始まった時と直った時だけにする(流れ図は 0 のまま流れ、画面は止まらない)。"""
        state = {"wait": 5.0, "failing": False}

        def ok() -> None:
            if state["failing"]:
                log.info("live: 読めるようになった")
            state.update(wait=5.0, failing=False)

        while True:
            try:
                self._loop(on_ok=ok)
            except Exception as exc:  # noqa: BLE001
                if not state["failing"]:
                    log.error("live: 読めない(%s)。間を空けて読み直す", type(exc).__name__)
                state["failing"] = True
                self._sleep(state["wait"])
                state["wait"] = min(state["wait"] * 2, 60.0)

    def _loop(self, on_ok: Callable[[], None]) -> None:
        from confluent_kafka import Consumer

        consumer = Consumer({
            "bootstrap.servers": self.bootstrap, "group.id": f"racopilot-live-{uuid.uuid4().hex[:8]}",
            "isolation.level": "read_committed", "enable.auto.commit": False, "auto.offset.reset": "latest",
        })
        consumer.subscribe(list(TOPICS))
        consumer.list_topics(timeout=10)          # Kafka に届かなければここで例外(届くまで読み直す)
        on_ok()
        started = since = datetime.now(UTC)
        seen = _Bounded(KEEP_IDS)
        next_tick = next_poll = next_open = time.monotonic()
        try:
            while True:
                for m in consumer.consume(num_messages=1000, timeout=0.5):
                    if m.error() is not None:
                        continue
                    try:
                        rec = json.loads(m.value())
                    except (TypeError, ValueError):
                        continue
                    if isinstance(rec, dict):
                        self.feed.on_record(m.topic(), rec)
                now = time.monotonic()
                if now >= next_tick:
                    next_tick = now + 1.0
                    self.feed.tick()
                if now >= next_poll:
                    next_poll = now + 2.0
                    since = self._new_incidents(seen, since, started)
                if now >= next_open:
                    next_open = now + OPEN_S
                    self.feed.set_open(self._open_counts())
        finally:
            consumer.close()

    def _new_incidents(self, seen: _Bounded, since: datetime, started: datetime) -> datetime:
        """作られたインシデント(V8 の created_at)を出す。created_at は取引を始めた時刻なので、長い取引で作られたものは
        少し前の時刻で後から見える。INCIDENT_LAG_S 遡って読み、出した ID は除く。起きる前に作られたものは出さない。"""
        now = datetime.now(UTC)
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT incident_id, title FROM incident WHERE created_at >= %s AND created_at > %s "
                                "ORDER BY created_at", (started, since - timedelta(seconds=INCIDENT_LAG_S))).fetchall()
        for r in rows:          # 業務のストアの接続は、行を名前で返す(racopilot.db)
            if seen.add(r["incident_id"]):
                self.feed.on_incident(r["incident_id"], r["title"])
        return now

    def _open_counts(self) -> dict[str, int]:
        """いま解決していない数。誰が開いても、API を起こし直しても同じ数(業務のストアから数える)。
        - incidents: open と confirmed(運用の指標の incidents_open と同じ)
        - alarms: 開いているアラーム
        - findings: 開いているアラームに入っている検知。アラームの count は、開いている検知の数(検査が解決した検知を引く)"""
        with self.pool.connection() as conn:
            a = conn.execute("SELECT count(*) AS alarms, COALESCE(sum(count), 0) AS findings FROM alarm "
                             "WHERE status = 'open'").fetchone()
            i = conn.execute("SELECT count(*) AS n FROM incident WHERE status IN ('open', 'confirmed')").fetchone()
        return {"findings": int(a["findings"]), "alarms": int(a["alarms"]), "incidents": int(i["n"])}
