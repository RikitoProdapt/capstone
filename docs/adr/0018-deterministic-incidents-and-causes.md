# ADR 0018: Group alarms into incidents and rank causes with deterministic rules, not the LLM

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; the decision has been in place since `incident-builder` was built.

## Context
The definite checks raise many alarms (each is a place × one hour; on the VM, about 20,000 alarms at the time of measurement). RA analysts need them grouped into incidents with a place ("tariff TRF-023", "network element X"), a ranked list of likely causes with the evidence for each, and an impact amount. Detection and remediation must keep working when the LLM is unavailable, and the same input should give the same incident so that analysts and auditors can follow it.

## Options
1. Ask the LLM to group alarms and suggest causes.
2. Fixed rules per alarm type and time window (for example "same check within 30 minutes is one incident").
3. Deterministic statistics and rules with no tuned thresholds: group by values that alarms share more than ordinary traffic would explain, and score causes by measured proportions.

## Decision
We adopt option 3 (`services/src/racopilot/detector/`). The LLM is not used anywhere in this package.
- Grouping (`bundling.py`): for each check, the share p of a value (such as `tariff_id=TRF-023`) in ordinary usage over the same period is counted from the analytics store. If k of the check's n open alarms carry that value, the probability P(Bin(n, p) ≥ k) says how surprising the concentration is. A value becomes a common place only if P × M < 1, where M is the number of (check, column, value) combinations seen; no person sets a number. The most surprising place is taken first, values that all members share are added, and alarms from different checks are joined only when their place is the same. Time proximity is not a condition, but a new alarm after an incident is mitigated starts a new incident (recurrence). Merges and splits made by analysts are kept. Incident IDs are carried over between runs.
- Cause ranking (`causes.py`): four kinds (tariff, mediation, partner, fraud), each with a fixed set of signs measured as proportions from the incident's alarms, findings and logs (for example the share of rating checks, the share of one `tariff_id`, a tariff change in the 7 days before). The score is the mean of the signs; every non-zero sign is listed as evidence with its counts. Causes confirmed earlier by analysts (`cause_feedback`) raise the confirmed kind for incidents with similar places.
- Impact (`impact.py`): recounted from the analytics store for the alarms' checks, places and hours. Amounts are the sum of finding deltas (over-charging positive, under-charging negative). What cannot be counted because records never arrived is estimated and marked `estimated: true`.
- `incident-builder` runs these after each load (ADR 0001).

## Rationale
- The steps must keep running when the LLM is down, and their output (incident, amount) feeds remediation, where amounts must come from records, not from a model (`docs/qa.md`).
- The same input gives the same incident and ranking, and each step can be explained with counts. An analyst can see why alarms were grouped and why a cause ranks first.
- With fixed rules (2), people have to choose and maintain windows and thresholds per check, and a broad value (such as `service=data`) that most traffic shares would join unrelated alarms.
- On the generated test data (seed 7), all 5 ground-truth incidents were found, the true cause was ranked first in all 5, and the impact was within ±10% for 4 of 5; the miss was mediation loss, where lost records can only be estimated (`evidence/eval/2026-12-16-detector.md`). This is the data the detector was developed on, so it is not an independent test.

## Trade-offs
- The four cause kinds and their signs are code. A new kind of cause needs a code change.
- Known limits of grouping: two different causes inside the same broad value can become one incident; counts are of alarms (place × hour), not records, so dense traffic makes small values look larger (`bundling.py`, "Known limits").
- One grouping run takes time as alarms accumulate: on the VM, 44 to 225 seconds per run (median 68 s), and alarm to incident was 108 s at the median and 211 s at P95 (`evidence/detection/2026-12-17-vm-alarm-to-incident.md`).
- The LLM is used afterwards only to explain these results (ADR 0013); it does not change them.

---

<a id="japanese"></a>

# ADR 0018: アラームのまとめと原因の順位は、LLM ではなく決まった規則で出す

状態: 採用。書き起こしたのは 2026-12-17 で、決定は `incident-builder` を作った時からのもの。

## 背景
確定側の検査は多くのアラームを出す(1つは場所 × 1時間。VM では測った時点で約 2 万件)。分析担当には、それをインシデントにまとめ、場所(「タリフ TRF-023」「装置 X」)と、ありそうな原因の順位と原因ごとの根拠と、影響額を付けたものが要る。検知と是正は LLM が使えない時も動き続ける必要があり、分析担当と監査が追えるよう、同じ入力からは同じインシデントが出るべきである。

## 選択肢
1. LLM にアラームをまとめさせ、原因を挙げさせる。
2. アラームの種類と時間の窓ごとに決めた規則(「同じ検査で 30 分以内なら1つ」など)。
3. 調整するしきい値の無い、決まった統計と規則。ふだんの通信では説明がつかないほどアラームが共有している値でまとめ、原因は数えた割合で点を付ける。

## 決定
3 を採る(`services/src/racopilot/detector/`)。このパッケージでは LLM をどこにも使わない。
- まとめ(`bundling.py`): 検査ごとに、ある値(`tariff_id=TRF-023` など)の、同じ期間のふだんの利用の中での割合 p を、分析用のストアで数える。その検査の開いているアラーム n 件のうち k 件がその値を持つとき、P(Bin(n, p) ≥ k) で集まり方の意外さを測る。値を共通の場所にするのは、P × M < 1(M は出てくる (検査, カラム, 値) の組の数)のときだけで、人が決める数は無い。最も意外な場所から取り、全員が共有する値を足し、検査をまたいでつなぐのは場所が同じときだけにする。時間の近さは条件にしないが、緩和済みのインシデントの後に出たアラームは新しいインシデント(再発)にする。分析担当がまとめた・分けた結果は守る。インシデントの ID は回をまたいで引き継ぐ。
- 原因の順位(`causes.py`): 4つの種類(料金、中継、提携先、不正)ごとに、決まった見え方を、インシデントのアラーム・finding・ログから数えた割合で測る(料金の検査の割合、1つの `tariff_id` の割合、直前 7 日の料金の変更など)。点数は見え方の平均で、0 でない見え方はすべて数と一緒に根拠に並べる。分析担当が前に確認した原因(`cause_feedback`)は、場所の似たインシデントで、確認された種類を上げる。
- 影響(`impact.py`): アラームの検査・場所・時間について、分析用のストアで数え直す。額は finding の差の合計(取りすぎは正、取り漏れは負)。記録が届かず数えられない分は見積もり、`estimated: true` を付ける。
- `incident-builder` が、取り込みのたびにこれらを動かす(ADR 0001)。

## 理由
- これらは LLM が止まっても動き続ける必要があり、結果(インシデント、額)は是正に使う。額はモデルではなく記録から出す(`docs/qa.md`)。
- 同じ入力から同じインシデントと順位が出て、どの段も数で説明できる。分析担当は、なぜまとまったか、なぜその原因が一番かを見られる。
- 決めた規則(2)は、窓としきい値を検査ごとに人が決めて保守することになり、通信の大半が共有する広い値(`service=data` など)で関係の無いアラームがつながる。
- 試験用に生成したデータ(種 7)で、正解のインシデント 5 件はすべて見つかり、正しい原因は 5 件とも1位、影響は 5 件中 4 件が ±10% 以内だった。外れたのは中継での欠損で、届かなかった記録は見積もるしかない(`evidence/eval/2026-12-16-detector.md`)。これは検知を作るのに使ったデータで、独立した試験ではない。

## 引き換え
- 原因の4つの種類とその見え方はコードである。新しい種類の原因にはコードの変更が要る。
- まとめの既知の限界: 同じ広い値の中にある2つの別の原因が、1つのインシデントになることがある。数えるのはアラーム(場所 × 時間)で記録ではないので、通信が濃いと小さい値が実際より多く見える(`bundling.py` の「既知の限界」)。
- アラームが溜まると、まとめ1回に時間がかかる。VM では1回 44〜225 秒(中央 68 秒)で、アラームからインシデントまでは中央 108 秒、P95 211 秒だった(`evidence/detection/2026-12-17-vm-alarm-to-incident.md`)。
- LLM は、その後でこの結果を説明するだけに使う(ADR 0013)。結果を変えはしない。
