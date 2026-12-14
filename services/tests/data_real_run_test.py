"""実際のデータの ra.* を loader と検知に通し、インシデントの一覧を確かめる。

入力は、Kafka から写し取った ra.* の流れ(`data/runtime/ra_stream.jsonl.gz`。作り方:
`uv run python -m racopilot.loader.record`)。無ければ、このテストは飛ばす。PostgreSQL と ClickHouse は実物。

正解(`data/generated/ground_truth.json`)を読むのは、このテストだけ。検知は読まない。正解からは
「どのカラムのどの値が原因か」と「どの検査が鳴るはずか」だけを取り、開いているインシデントの一覧と突き合わせる。
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from racopilot.loader.core import apply_batch
from racopilot.loader.kafka_loop import Detection, default_hooks
from racopilot.loader.record import DEFAULT_PATH, replay

ROOT = Path(__file__).resolve().parents[2]
GROUND_TRUTH = ROOT / "data" / "generated" / "ground_truth.json"
BATCH = 2000

pytestmark = pytest.mark.skipif(
    not (Path(DEFAULT_PATH).exists() and GROUND_TRUTH.exists()),
    reason="写し取った ra.* の流れ(data/runtime/ra_stream.jsonl.gz)か正解のファイルが無い")


def element_tokens(messages) -> dict[str, str]:
    """装置の短い名前(ファイル名に入っている) -> ne_token。ra.file から作る(鍵は使わない)。"""
    out: dict[str, str] = {}
    for m in messages:
        if m.topic == "ra.file":
            v = json.loads(m.value) if isinstance(m.value, (bytes, str)) else m.value
            if v.get("ne_token") and v["source_file"].startswith("USG_"):
                out[v["source_file"].split("_")[1]] = v["ne_token"]
    return out


def expected_places(truth: dict, tokens: dict[str, str]) -> list[tuple[str, list[dict[str, str]], set[str]]]:
    """正解 -> (名前, 場所の言い方として認めるもの, その場所で鳴るはずの検査)。

    装置2台で起きた二重課金は、装置ごとに1つの場所(2台に共通する値は無いので、1つの場所にはならない)。
    """
    out = []
    for inc in truth["incidents"]:
        dims, controls, kind = inc["dims"], set(inc["expected_controls"]), inc["gt_incident_id"]
        short = lambda host: tokens[host.split(".")[0]]  # noqa: E731
        if "tariff_id" in dims:
            out.append((kind, [{"tariff_id": dims["tariff_id"], "rating_group": dims["rating_group"]}], controls))
        elif "ne_host" in dims:
            out.append((kind, [{"ne_token": short(dims["ne_host"])}], controls))
        elif "ne_hosts" in dims:
            for host in dims["ne_hosts"]:
                out.append((f"{kind}/{host.split('.')[0]}", [{"ne_token": short(host)}], controls))
        elif "partner_id" in dims:
            out.append((kind, [{"partner_id": dims["partner_id"]}], controls))
        else:
            # 確定側のアラームに cell_cluster が載っていれば cell_cluster、載っていなければその circle
            out.append((kind, [{"rating_group": dims["rating_group"], "cell_cluster": dims["cell_cluster"]}] +
                        [{"rating_group": dims["rating_group"], "circle": c} for c in dims["circles"]], controls))
    return out


def test_real_stream_gives_one_open_incident_per_cause(analytics, pg_dsn, capsys):
    messages = list(replay())
    truth = json.loads(GROUND_TRUTH.read_text(encoding="utf-8"))
    expected = expected_places(truth, element_tokens(messages))
    assert len(truth["incidents"]) == 5 and len(expected) == 6

    # loader と同じ進め方: 束ごとに取り込み、検知は `Detection` がまとめて呼ぶ
    detection = Detection(analytics, pg_dsn, *default_hooks())
    started = time.perf_counter()
    for i in range(0, len(messages), BATCH):
        batch = messages[i:i + BATCH]
        t = time.perf_counter()
        result = apply_batch(batch, analytics, pg_dsn)
        detection.note(result, time.perf_counter() - t)
        if detection.due(caught_up=i + BATCH >= len(messages)):
            detection.run()
    seconds = time.perf_counter() - started

    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        incidents = conn.execute("SELECT * FROM incident WHERE status = 'open'").fetchall()
        by_status = dict(Counter(r["status"] for r in conn.execute("SELECT status FROM incident")))
        alarms = conn.execute("SELECT incident_id, control, side, status FROM alarm").fetchall()
    open_alarms = [a for a in alarms if a["status"] == "open"]
    assert all(a["incident_id"] for a in open_alarms)                      # 開いているアラームは、どれかに入っている
    controls_in = {i["incident_id"]: Counter() for i in incidents}
    for a in open_alarms:
        assert a["incident_id"] in controls_in                             # 開いているインシデントに入っている
        controls_in[a["incident_id"]][a["control"]] += 1
    for inc in incidents:                                                  # 数えるのは開いているアラームだけ
        assert inc["alarm_count"] == sum(controls_in[inc["incident_id"]].values()) > 0

    def place(inc):
        return {p["column"]: p["value"] for p in inc["signature"]}

    matched: dict[str, dict] = {}
    for name, places, controls in expected:
        hits = [i for i in incidents if place(i) in places]
        assert len(hits) == 1, (name, [i["title"] for i in hits])           # 原因ごとに、開いているインシデントは1つ
        matched[name] = hits[0]
        assert set(controls_in[hits[0]["incident_id"]]) - {"VOLUME_SHIFT"} <= controls, name
        assert set(controls_in[hits[0]["incident_id"]]) & controls, name
    assert len({i["incident_id"] for i in matched.values()}) == len(expected)

    # 正解の検査のアラームは、正解のインシデントの外に出ていない(circle ごとなどに割れていない)
    explained = {i["incident_id"] for i in matched.values()}
    for name, _, controls in expected:
        for inc in incidents:
            if inc["incident_id"] not in explained:
                assert not (set(controls_in[inc["incident_id"]]) & controls), (name, inc["title"])

    # 原因の順位: 正解の原因が一番上
    top = {name: inc["causes"][0]["cause"] for name, inc in matched.items()}
    by_id = {i["gt_incident_id"]: i["root_cause_class"] for i in truth["incidents"]}
    assert top == {name: by_id[name.split("/")[0]] for name in matched}

    # 影響額: 確定側の所見から測った額は、正解の額と合う
    by_gt = {i["gt_incident_id"]: i for i in truth["incidents"]}
    tariff = matched["INC-GT-1"]["impact"]
    assert tariff["amount_over"] == pytest.approx(by_gt["INC-GT-1"]["expected_over_amount"], abs=0.01)
    # 相手先: 未課金の記録(1件ずつの finding)と精算の行は同じお金。1回だけ数える。
    # 届いた記録の分は「数えた額」、届いていない記録の分(行の残り)は「見積もり」として分けて出る
    partner, gt4 = matched["INC-GT-4"]["impact"], by_gt["INC-GT-4"]
    assert partner["measured"]["amount_under"] == pytest.approx(gt4["detail"]["unrated_amount"], abs=0.01)
    assert partner["estimated"] is True and partner["estimate"]["lines"]["amount_under"] == pytest.approx(
        gt4["detail"]["missing_amount"], abs=0.01)
    assert partner["estimate"]["lines"]["missing_records"] == gt4["absent_record_count"]
    assert partner["amount_under"] == pytest.approx(gt4["expected_under_amount"], abs=0.01)
    assert partner["measured"]["findings"] == gt4["expected_controls"]["UNRATED_USAGE"]
    # 中継の取り漏れ: 記録が無いので全部が見積もり(数えた額は 0)。額は下に出すだけ(区切りの端は入らない)
    mediation = matched["INC-GT-2"]["impact"]
    assert mediation["estimated"] is True and mediation["measured"]["amount_under"] == 0
    # 不正: 所見のある加入者は、zero-rating が付かないタリフの 5 人(付くタリフの 3 人は、無料が正しいので所見にならない)
    fraud_detail = by_gt["INC-GT-5"]["detail"]
    assert matched["INC-GT-5"]["impact"]["measured"]["subscribers"] == len(fraud_detail["msisdns_on_non_zero_rated_tariff"])

    # たまった分を1回で取り込んだ: 検知は追いついてから1回。作っては消したインシデントは無い
    assert detection.runs == 1 and set(by_status) == {"open"}
    # 検知までの時間に使う2つの時刻: 最も早く届いた記録 → 最初のアラームを検知した時刻
    for name, inc in matched.items():
        assert inc["first_arrival_at"] is not None and inc["first_arrival_at"] <= inc["opened_at"], name
    # 根拠: 本当の件数(alarm_count)と見本の ID(5件まで)を分けて持つ。数は指数表記にしない
    for inc in incidents:
        for cause in inc["causes"]:
            for item in cause["evidence"]:
                assert len(item["alarm_ids"]) == min(5, item["alarm_count"]) and "e+" not in item["text"]
    assert max(i["alarm_count"] for c in matched["INC-GT-4"]["causes"] for i in c["evidence"]) == 273
    # 順位表: share は同じカラムの中の割合(0〜1)
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        shares = conn.execute("SELECT min(share) AS low, max(share) AS high FROM ranking_entry").fetchone()
    assert 0 <= shares["low"] and shares["high"] <= 1

    # 正解に無い、開いているインシデント
    others = [i for i in incidents if i["incident_id"] not in explained]
    definite_others = [i for i in others if set(controls_in[i["incident_id"]]) != {"VOLUME_SHIFT"}]
    degree_others = [i for i in others if set(controls_in[i["incident_id"]]) == {"VOLUME_SHIFT"}]
    # 確定側: 場所の見つからないアラームは、検査ごとに1つにまとめる。だから、正解の検査のほかに鳴った検査の数まで
    stray_controls = {a["control"] for a in open_alarms if a["side"] == "definite"} - \
        set().union(*(c for _, _, c in expected))
    assert len(definite_others) <= len(stray_controls)
    # 程度側だけのインシデント: 1つが1つの場所(同じ場所は日をまたいで1つにまとまる)。偶然で出る場所は、測りもの
    # 1つにつき「過去と同じ長さの期間に1つ未満」になるようにアラームの条件を作ってある(ranking.odd)。この流れは
    # 14日で、過去として使えるのは最大13日なので、期間は2つ分に満たない。測りものは4つ → 4 × 2 = 8 が上限。
    # 本当に起きたずれ(不正を別の切り口から見たもの、週末の減り)もここに入る。
    assert len(degree_others) <= 4 * 2

    with capsys.disabled():
        def say(text: str) -> None:                     # 端末の文字コードで出せない字は、落とさずに逃がす
            sys.stdout.buffer.write((text + "\n").encode(sys.stdout.encoding or "utf-8", "backslashreplace"))
            sys.stdout.flush()

        say(f"\n[real run] {len(messages)} messages, {seconds:.1f}s, detection runs {detection.runs}, "
              f"incidents {by_status}")
        for name, inc in sorted(matched.items()):
            impact = inc["impact"]
            say(f"  {name}: {inc['title']} | over {impact['amount_over']} under {impact['amount_under']} "
                  f"| {inc['causes'][0]['cause']}")
        for inc in others:
            say(f"  other: {inc['title']}")
