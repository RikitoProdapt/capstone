"""ライブの画面(console の Live)に流す出来事。ファイルが届いてから、隠され、ストアに入り、検知・アラーム・インシデントに
なるまでを、1つずつ出来事にする。形は docs/contracts.md の「ライブの出来事」。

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
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger(__name__)

STAGES = ("arrived", "masked", "stored", "detected", "alarm", "incident")
TOPICS = ("ra.file", "ra.reject", "ra.loaded", "ra.finding", "ra.alarm")
MASK_HOLD_S = 2.0      # ファイルの終わり(TRAILER)を見てから、はじいた行(ra.reject。別の列)が届くのを待つ時間
# 足りないまま(incomplete)と言うのは、後から隠したファイルがストアに入り終えた(loader がそこを過ぎた)のに、このファイルが
# 足りないとき。待つ時間だけでは決めない(loader が溜まった分を読んでいる間は、取りこぼしが無くても長く待つ)。
# 取り込みは 10 秒ごとに塊で確定させるので、OVERTAKE_S より後に隠したものだけを「後から」と数える。
# 追い越された後も、ra.loaded の届く遅れの分は GRACE_S 待つ
OVERTAKE_S = 5.0
GRACE_S = 10.0
WINDOW_S = 60.0        # 流れ図の per_min の幅
KEEP_EVENTS = 2000     # つなぎ直したときに続きから送れる数
KEEP_FILES = 5000      # 追っているファイルの数の上限(古いものから忘れる)
KEEP_IDS = 50000       # 出したアラームの ID を覚えておく数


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
        self.recent: dict[str, deque[tuple[float, int]]] = {s: deque() for s in STAGES}
        self.findings: dict[tuple[str, str | None], int] = {}
        self.opened = _Bounded(KEEP_IDS)
        self.cleared = _Bounded(KEEP_IDS)
        self.done_masked = 0.0      # ストアに入り終えたファイルのうち、最も後に隠したものの時刻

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
            # 起きる前にストアに入った分は数えていないので、足りなくても「足りない」とは言わない(partial)
            f["arrived"] = now
            f["partial"] = kind == "TRAILER"
            self._emit("arrived", rec.get("arrived_at") or iso(now), file=name, count=None)
        if kind == "TRAILER" and "trailer" not in f:
            f["trailer"] = now
            f["count"] = int(rec.get("arrived_count") or 0)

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

    def _maybe_stored(self, name: str, f: dict[str, Any], *, stalled: bool = False) -> None:
        if not f.get("masked") or f.get("stored_done"):
            return
        stored, expected = f.get("stored", 0), f["expected"]
        if stored >= expected:
            f["stored_done"] = True
            self.done_masked = max(self.done_masked, f["masked"])
            # 読み直しで同じ件数が2回届くことがある。ファイルの件数を超えては出さない
            self._emit("stored", iso(self.clock()), file=name, count=expected, expected=expected)
        elif stalled:
            f["stored_done"] = True
            if not f.get("partial"):
                self._emit("stored", iso(self.clock()), file=name, count=stored, expected=expected, incomplete=True)

    def _emit(self, stage: str, t: str, **fields: Any) -> None:
        self.seq += 1
        self.events.append({"type": "event", "seq": self.seq, "t": t, "stage": stage, **fields})
        weight = fields.get("count") if stage == "detected" else 1
        self.recent[stage].append((self.clock(), int(weight or 0)))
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
                elif f.get("masked") and not f.get("stored_done") and self.done_masked > f["masked"] + OVERTAKE_S:
                    f.setdefault("overtaken", now)
                    if now - max(f["overtaken"], f.get("progress", 0)) > GRACE_S:
                        self._maybe_stored(name, f, stalled=True)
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
                elif f.get("masked") and not f.get("stored_done"):
                    waiting["stored"].append(f["masked"])
            stages = {}
            for s in STAGES:
                since = waiting.get(s, [])
                stages[s] = {"per_min": sum(w for _, w in self.recent[s]), "waiting": len(since),
                             "oldest_wait_s": round(now - min(since), 1) if since else 0}
            return {"type": "summary", "t": iso(now), "stages": stages}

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

    def start(self) -> Feed:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="live-feed", daemon=True)
                self._thread.start()
        return self.feed

    def _run(self) -> None:
        while True:
            try:
                self._loop()
            except Exception as exc:  # noqa: BLE001 落ちても起き直す(画面は「つなぎ直し中」のまま待つ)
                log.error("live: 読み直す(%s)", type(exc).__name__)
                time.sleep(5)

    def _loop(self) -> None:
        from confluent_kafka import Consumer

        consumer = Consumer({
            "bootstrap.servers": self.bootstrap, "group.id": f"racopilot-live-{uuid.uuid4().hex[:8]}",
            "isolation.level": "read_committed", "enable.auto.commit": False, "auto.offset.reset": "latest",
        })
        consumer.subscribe(list(TOPICS))
        known = self._incident_ids()
        since = datetime.now(UTC)
        next_tick = next_poll = time.monotonic()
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
                    since = self._new_incidents(known, since)
        finally:
            consumer.close()

    def _incident_ids(self) -> set[str]:
        with self.pool.connection() as conn:
            return {r[0] for r in conn.execute("SELECT incident_id FROM incident").fetchall()}

    def _new_incidents(self, known: set[str], since: datetime) -> datetime:
        """前に見た後に変わったインシデントのうち、初めて見る ID を「作った」として出す(表に作った時刻が無いため)。"""
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT incident_id, title, updated_at FROM incident WHERE updated_at > %s "
                                "ORDER BY updated_at", (since,)).fetchall()
        for incident_id, title, updated_at in rows:
            since = max(since, updated_at)
            if incident_id not in known:
                known.add(incident_id)
                self.feed.on_incident(incident_id, title)
        return since
