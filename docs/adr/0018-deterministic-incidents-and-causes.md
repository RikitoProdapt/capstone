# ADR 0018: Group alarms into incidents and rank causes with deterministic rules, not the LLM

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; in place since `incident-builder` was built.

## Context
The definite checks raise many alarms (one per place × hour; about 20,000 on the VM when measured). Analysts need them grouped into incidents with a place ("tariff TRF-023"), ranked causes with evidence, and an impact amount. This must work without the LLM, and the same input must give the same incident so analysts and auditors can follow it.

## Options
1. The LLM groups alarms and suggests causes.
2. Fixed rules per alarm type and window ("same check within 30 minutes is one incident").
3. Deterministic statistics with no tuned thresholds.

## Decision
Option 3 (`services/src/racopilot/detector/`); no LLM in this package.
- Grouping (`bundling.py`): a value (e.g. `tariff_id=TRF-023`) shared by k of a check's n open alarms is a common place only if P(Bin(n, p) ≥ k) × M < 1, where p is its share of ordinary usage and M the number of combinations tested. Different checks join only on the same place. A new alarm after mitigation starts a new incident. Analysts' merges and splits are kept.
- Causes (`causes.py`): four kinds (tariff, mediation, partner, fraud), each scored as the mean of fixed signs measured as proportions; every non-zero sign is shown with its counts. Analyst-confirmed causes (`cause_feedback`) raise that kind for similar places.
- Impact (`impact.py`): recounted from ClickHouse as the sum of finding deltas (over-charging positive); amounts for records that never arrived are marked `estimated: true`.

Why: it keeps working when the LLM is down, and remediation amounts must come from records ([ai-use](../ai-use.md)). Results are repeatable and explainable by counts. Fixed rules need per-check windows and thresholds, and a broad value like `service=data` would join unrelated alarms.

## Trade-offs
- On seed 7: 5 of 5 incidents found, true cause first in 5, impact within ±10% in 4 (the miss is mediation loss, which can only be estimated). Development data, not an independent test ([evidence](../../evidence/eval/2026-12-16-detector.md)).
- A new cause kind needs a code change.
- Two causes inside one broad value can merge; counts are alarms, not records, so dense traffic inflates small values (`bundling.py`, "Known limits").
- A grouping run takes 44–225 s on the VM (median 68 s), a main part of alarm-to-incident time ([ADR 0001](0001-detect-on-arrival.md), [evidence](../../evidence/detection/2026-12-17-vm-alarm-to-incident.md)).

---

<a id="japanese"></a>

# ADR 0018: アラームのまとめと原因の順位は、LLM ではなく決まった規則で出す

状態: 採用。書き起こしたのは 2026-12-17 で、`incident-builder` を作った時からの決定。

## 背景
確定側の検査は多くのアラームを出す(場所 × 1時間で1件。測った時の VM で約 2 万件)。分析担当には、場所(「料金 TRF-023」)、根拠つきの原因の順位、影響額を持つインシデントにまとめたものが要る。これは LLM 無しで動き、同じ入力から同じインシデントができ、分析担当と監査が追える必要がある。

## 選択肢
1. LLM にアラームをまとめさせ、原因を挙げさせる。
2. アラームの種類と時間幅ごとの決まり(「同じ検査が 30 分以内なら1つ」など)。
3. 調整するしきい値の無い、決まった統計と規則。

## 決定
3 を採る(`services/src/racopilot/detector/`)。このパッケージでは LLM を使わない。
- まとめ(`bundling.py`):ある検査の開いたアラーム n 件のうち k 件が持つ値(`tariff_id=TRF-023` など)は、P(Bin(n, p) ≥ k) × M < 1 の時だけ共通の場所とする。p はふつうの利用でのその値の割合、M は試した組み合わせの数。違う検査は同じ場所の時だけつなぐ。抑えた後の新しいアラームは新しいインシデントにする。分析担当の合併と分割は残す。
- 原因(`causes.py`):4 種類(料金、中継、相手事業者、不正)。それぞれ割合で測る決まった兆候の平均で点をつけ、0 でない兆候はすべて数とともに見せる。分析担当が確定した原因(`cause_feedback`)は、似た場所でその種類を上げる。
- 影響(`impact.py`):ClickHouse から検出の差額の合計として数え直す(取りすぎが正)。届かなかった記録の分は `estimated: true` の印をつける。

理由:LLM が止まっても動き、是正の金額は記録から出す必要がある([ai-use](../ai-use.md))。結果は毎回同じで、数で説明できる。決まりで分けると、検査ごとに時間幅としきい値が要り、`service=data` のような広い値で関係の無いアラームがつながる。

## 引き換え
- seed 7 で:インシデント 5 件中 5 件を見つけ、5 件とも本当の原因が1位、影響額は 4 件で ±10% 以内(外れは中継の欠落で、推定しかできない)。開発に使ったデータで、独立した試験ではない([証跡](../../evidence/eval/2026-12-16-detector.md))。
- 新しい原因の種類にはコードの変更が要る。
- 1つの広い値の中の2つの原因が1つにまとまりうる。数えるのは記録ではなくアラームなので、流量が多いと小さな値が大きく見える(`bundling.py` の「Known limits」)。
- まとめ1回は VM で 44〜225 秒(中央 68 秒)で、アラームからインシデントまでの時間の大きな部分を占める([ADR 0001](0001-detect-on-arrival.md)、[証跡](../../evidence/detection/2026-12-17-vm-alarm-to-incident.md))。
