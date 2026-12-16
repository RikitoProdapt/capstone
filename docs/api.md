# API(`/api/v1`)

`docs/contracts.md` 8章の実装の形。コンソール(`console/`)はこの文書だけを見て作れる。
実装は `services/src/racopilot/api/`。起動は `services/` で `uv run python -m racopilot.api`(ポート 8080)。loader と detector は別のプロセス(`python -m racopilot.loader`)で動かす。

## 1. 共通の決まり

### 認証
- `POST /auth/login` で受け取った `access_token` を、以後のすべてのリクエストに `Authorization: Bearer <token>` で付ける。
- サーバはリクエストごとに、セッション、利用者が有効か、役割を PostgreSQL で確かめ直す。役割を外すと、次のリクエストから効く。
- トークンが無い・壊れている・期限切れ・セッションが切られている → `401 unauthenticated`。
- 権限が無い → `403 forbidden`。本文に対象の中身は入らない(存在するかどうかも分からない)。拒否は監査記録に残る。

### 書き込みと `Idempotency-Key`
- `POST` `PUT` `DELETE` には `Idempotency-Key` ヘッダが要る(英数字と `._:-` の 8〜128 文字)。無いと `400 idempotency_key_required`。
  例外は `POST /auth/login` と `POST /auth/logout`(付けなくてよい)。
- 同じキー・同じ利用者・同じ経路・同じ本文 → 前の応答をそのまま返す。応答ヘッダに `Idempotency-Replayed: true` が付く。
- 同じキーで本文が違う → `409 idempotency_key_reused`。
- 同じキーの処理がまだ終わっていない → `409 idempotency_in_progress`。少し待って、同じキーで送り直す。
  処理中とみなすのは 15 分まで(いちばん長いリクエストである copilot の1回の発言より十分に長い)。その間、同じキーの再送は
  もう一度処理を走らせない。
- 失敗した処理(4xx / 5xx)は覚えない。同じキーでやり直せる。
- 権限の判定は、前の応答を返す前に行う。役割を外された利用者には、覚えてある応答も返さない。
- `POST /unmask` だけは応答を覚えない(平文をストアに残さないため)。同じキーでも毎回処理し、毎回監査記録に残る。

### 足跡(trace)
- リクエストに W3C の `traceparent` があれば、その trace id を引き継ぐ。無ければ新しく作る。
- 応答には必ず `traceparent` と `X-Trace-Id`(32桁の16進)が付く。エラーの本文にも `trace_id` が入る。
- 同じ trace id が、監査記録、LLM の呼び出しの記録、executor の処理に付く。

### エラーの形(すべて同じ)
```json
{"error": {"code": "validation_error", "message": "入力の形か範囲が正しくない", "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
           "fields": [{"path": "body.amount", "reason": "greater_than"}]}}
```
`fields` は `validation_error` のときだけ。入力された値は返さない。

`403 forbidden` のうち、本人の権限の範囲についての拒否だけは、理由を `reason` で返す(画面が理由を示せるように)。
```json
{"error": {"code": "forbidden", "message": "この操作は許可されていない", "trace_id": "…", "reason": "limit_exceeded"}}
```
| `reason` | いつ |
|---|---|
| `limit_exceeded` | 役割の上限の行はあるが、額が上限を超える(1加入者あたりか合計。下の「上限の数え方」) |
| `no_limit_for_role` | その種類(`kind` × `scope`)の是正を、自分の役割では提案・承認できない(上限の行が無い) |
| `self_approval` | 自分が提案した是正、自分が依頼した取り消しを承認しようとした |
| `already_approved_by_same_person` | 同じ人が2回承認しようとした |
| `role_already_covered` | 2人の承認が要る是正で、自分の役割の承認は既にそろっている(もう一方の役割が要る) |

ほかの拒否(役割が無い、担当の circle の外、本人の分でない、マスクの解除の権限が無い、など)には `reason` が無い。
これらは対象があるかどうかや、どこにあるかを表しうるので、理由は監査記録にだけ書く。
上限の数え方: 1加入者あたりの額は、同じインシデント(インシデントなしどうしも同じ扱い)の、生きているほかの補償と
合わせた額で見る。取り消しの承認は、取り消す額(実行できた分)で見る。自分の上限は `GET /me` の `limits`。

| HTTP | code | いつ |
|---|---|---|
| 400 | `idempotency_key_required` `idempotency_key_invalid` | 書き込みにキーが無い・形が違う |
| 401 | `unauthenticated` `invalid_credentials` | ログインしていない / ログインの失敗 |
| 403 | `forbidden` | 権限が無い(役割、担当の circle、上限、本人の承認など。理由は監査記録だけに書く) |
| 404 | `not_found` | 対象が無い、経路が無い |
| 409 | `idempotency_key_reused` `idempotency_in_progress` `illegal_transition` `incident_merged` `session_scope_mismatch` `overlapping_adjustment` `reversal_in_progress` `adjustment_in_progress` `not_confirmed` `covered_by_bulk_credit` `bundling_in_progress` | |
| 413 | `payload_too_large` | 本文が 64 KiB を超える(読みながら数える。`Content-Length` の無い chunked の本文にも効く) |
| 422 | `validation_error` `clear_identifier_in_query` `unknown_tariff_version` `not_assignable` `no_matching_alarms` `would_empty_incident` | 型・範囲・知らない項目 / 検索の語に平文の番号らしいものがある / 巻き戻し先の版の記録が無い |
| 500 | `internal_error` | 中身は返さない |
| 503 | `vault_unavailable` | 保管庫につながっていない |

### そのほか
- 本文は JSON。知らない項目があると 422。日時は ISO 8601(UTC)、日付は `YYYY-MM-DD`、金額は数値(INR)。
- 加入者のトークンは `98XX-CIRCLE07-SUB_I4LO4P5GFFQE` の形。平文の番号を経路や検索の語に入れると 422 になる。
- CORS: `CONSOLE_ORIGINS`(カンマ区切り。既定は `http://localhost:5173,http://127.0.0.1:5173`)だけを許す。
- ログには、リクエストの本文も、平文の値も書かない(アクセスログは切ってあり、足跡に残るのは経路のひな型・状態・時間だけ)。

### 役割と、できること
| 役割 | できること |
|---|---|
| `ra_analyst` | インシデント、ランキング、影響、検索、加入者の請求(全 circle)、是正の提案、copilot |
| `fraud_investigator` | `ra_analyst` と同じ + 不正調査のメモ(`restricted_notes`、`fraud_note` の文書) |
| `care_agent` | 担当の circle の加入者の請求と copilot、単発の補償の提案(上限つき)、検索(タリフの条項と、担当の circle の苦情) |
| `partner_agent` `retail_agent` | 自分の経路のチャージの状況だけ(`/subscribers/{t}/recharges`、加入者の copilot)。利用の履歴と位置は返らない |
| `approver_ops` `approver_finance` | 是正の承認・却下、取り消しの依頼と承認、失敗した分のやり直し、インシデントと影響の閲覧 |
| `security_admin` | 監査記録、役割の付け外し(自分自身には付けられない)、セッションの切断 |
| 個別の権限 `unmask` | `POST /unmask`(役割とは別に、利用者ごとに付ける。解除できる範囲は、その人が請求を読める範囲と同じ) |

取り消しの依頼(`POST /adjustments/{id}/reverse`)は `ra_analyst` `fraud_investigator` も出せる。依頼だけでは何も動かない。

### `GET /health`(`/api/v1` の外。認証なし)
200 `{"status": "ok"}`。プロセスが生きているかだけを返す(起動スクリプトとコンテナの確認用)。

## 2. 認証

### `POST /auth/login`
```json
{"user_id": "analyst1", "password": "…"}
```
200:
```json
{"access_token": "eyJ…", "token_type": "Bearer", "expires_at": "2026-12-14T10:00:00Z",
 "user": {"user_id": "analyst1", "display_name": "RA Analyst 1", "roles": ["ra_analyst"],
          "entitlements": [], "circle": null, "channel": null}}
```
失敗は 401 `invalid_credentials`(利用者がいないのか、パスワードが違うのかは区別しない)。

### `GET /auth/demo-users`・`POST /auth/demo-login`(クイックログイン)

利用者を選び、全員共通の合言葉で入る口。データは合成で、本番の水準の認証ではない(2026-12-16、本人の判断)。
合言葉は数文字で、`.secrets/demo.passphrase`(`deploy/secrets.sh` が作る。api には `DEMO_PASSPHRASE_FILE`)。無い環境では閉じる。

- `GET /auth/demo-users` → `{"users": [{"user_id", "display_name", "roles"}]}`(使える利用者。閉じていれば空)
- `POST /auth/demo-login` `{"user_id": "analyst1", "passphrase": "…"}` → `POST /auth/login` と同じ形。監査記録の `login` の
  `detail` に `{"method": "demo"}` を残す。合言葉が違えば 401(`invalid_credentials`、監査の理由 `bad_passphrase`)。
  送り元ごとに 10 分で 5 回間違えたら、その間は正しくても 429(`too_many_attempts`)。閉じていれば 404。

### `POST /auth/logout`
本文なし。200 `{"ok": true}`。そのセッションは以後 401 になる。

### `GET /me`
200: `login` の `user` と同じ形に、自分の役割の是正の上限(`limits`)が加わる。画面の出し分けに使う(判定そのものはサーバが行う)。
```json
{"user_id": "care07", "display_name": "…", "roles": ["care_agent"], "entitlements": [], "circle": "CIRCLE07",
 "channel": null,
 "limits": [{"role": "care_agent", "action": "propose", "kind": "credit", "scope": "single",
             "max_per_subscriber": 500.0, "max_total": 500.0}]}
```
- `limits` は役割ごとの行(`action`: `propose|approve`)。どれか1つの役割の行に、1加入者あたりと合計の両方が収まれば通る。
  `null` はその軸に上限なし。行が無い `kind` × `scope` は、提案・承認できない(`403` の `reason: no_limit_for_role`)。
- `login` の応答の `user` には `limits` は入らない。

## 3. インシデント

### `GET /incidents?status=&limit=50&offset=0&assignee=&unassigned=false`
`status`: `open|confirmed|mitigated|closed|merged|cleared|all`。繰り返して複数指定できる(`?status=closed&status=merged`)。`limit` 1〜200。
`assignee`(利用者 ID)でその人が担当のものだけ、`unassigned=true` で担当の無いものだけに絞る(`status` と組み合わせられる)。
- 省くと、手を付けるものだけ(`merged` と `cleared` を除く)。`cleared` は、アラームが上流で全部消えたもの(`alarm_count` 0)。
  見るときは `status=cleared`。全部は `status=all`。
- 並びは影響の大きい順: 数えた額(`impact.measured` の `amount_under + amount_over`)の大きい順、次に見積もりの額
  (`impact.estimate`)の大きい順、同じなら `first_alarm_at` の新しい順。数えた額のあるものが、見積もりだけのものより先に来る。
```json
{"items": [{"incident_id": "INC-0001", "status": "open", "merged_into": null,
            "title": "Data over-charge on PP199",
            "signature": [{"column": "tariff_id", "value": "PP199"}],
            "opened_at": "2026-12-12T06:20:00Z", "first_alarm_at": "2026-12-12T06:20:00Z",
            "updated_at": "2026-12-12T06:40:00Z", "alarm_count": 1,
            "top_cause": {"cause": "tariff", "score": 0.82}, "confirmed_cause": null, "assigned_to": null,
            "impact": {"subscribers": 13, "amount_over": 260.0, "amount_under": 0.0, "estimated": false},
            "remediation": {"counts": {"needs_attention": 1, "proposed": 1}, "top": "needs_attention"}}],
 "total": 1, "limit": 50, "offset": 0, "counts": {"open": 1, "merged": 1}}
```
- `remediation`: その件の是正の要約(是正が無ければ `null`)。是正ごとに、人の手がどれだけ要るかの状態にまとめ、状態ごとの件数
  (`counts`)と、いちばん手のかかる状態(`top`)を返す。手のかかる順: `needs_attention`(実行が止まり人を待つ)、`failed`、
  `reversal_pending`(取り消しの依頼・承認済みで実行待ち)、`proposed`(承認待ち)、`running`(承認済み・実行中)、`done`(照合済み)。
  却下(`rejected`)と取り消し済み(`reversed`)は数えない。「どれから手を付けるか」で、要対応の件を先に見つけるのに使う。
- `counts`: 状態ごとの件数(画面のタブの件数に使う)。`assignee` / `unassigned` の絞り込みは効き、`status` の絞り込みは効かない。
  タブごとの中身は、手元で分けずに `status` で絞って読む(手元で分けると、`limit` を超えた分がタブから欠ける)。
一覧には、誰に対しても不正調査のメモを入れない。

### `GET /incidents/assignees`(`incident.assign`: `ra_analyst` / `fraud_investigator`)
担当にできる人(分析の役割 `ra_analyst` か `fraud_investigator` を持つ有効な利用者)と、それぞれが担当している閉じていない
(`open` `confirmed` `mitigated`)インシデントの数。担当を決めるときの負荷を見るのに使う。
```json
{"items": [{"user_id": "analyst1", "display_name": "RA analyst 1", "open_incidents": 3}]}
```

### `PUT /incidents/{incident_id}/assignee`(`incident.assign`: `ra_analyst` / `fraud_investigator`)
担当を決める。`null` で担当を外す。
```json
{"user_id": "fraud1"}
```
200: `GET /incidents/{id}` と同じ形(`assigned_to` `assigned_by` `assigned_at` が入る。外したときは3つとも `null`)。
- 担当にできるのは `/incidents/assignees` に出る人だけ。それ以外(承認者、無効な利用者、いない利用者)は `422 not_assignable`。
- 閉じていれば `409 illegal_transition`、`merged` は `409 incident_merged`。
- 監査記録: `incident_assigned`(`detail`: `from`、`to`)。
- 担当は目印で、権限は変えない(担当でない分析担当も、これまでどおり確定・提案・閉じることができる)。

### `GET /incidents/{incident_id}`
```json
{"incident_id": "INC-0001", "status": "open", "merged_into": null, "signature": [{"column": "tariff_id", "value": "PP199"}],
 "title": "…", "opened_at": "…", "first_alarm_at": "…", "updated_at": "…", "alarm_count": 1,
 "causes": [{"cause": "tariff", "score": 0.82, "evidence_score": 0.82,
             "evidence": [{"kind": "tariff_release", "strength": 0.9, "text": "…", "alarm_ids": ["…"]}]}],
 "impact": {"subscribers": 13, "amount_over": 260.0, "amount_under": 0.0, "findings": 13, "by_circle": [],
            "estimated": false, "measured": {}, "measured_from": "findings", "estimate": null},
 "confirmed_cause": null, "confirmed_by": null, "assigned_to": null, "assigned_by": null, "assigned_at": null,
 "alarms": [{"alarm_id": "…", "control": "RATING_MISMATCH",
             "dims": {"service": "data", "rating_group": "default", "tariff_id": "PP199", "circle": "CIRCLE07"},
             "bucket_start": "2026-12-12T06:00:00Z", "count": 13, "amount_over": 260.0, "amount_under": 0.0,
             "subscribers": 13, "first_event_time": "…", "last_event_time": "…", "first_detected_at": "…",
             "updated_at": "…", "status": "open", "sample_refs": []}],
 "closure": null,
 "adjustments": [{"adjustment_id": "…", "kind": "credit", "scope": "bulk", "status": "proposed",
                  "subscriber_count": 13, "total_amount": 650.0, "requested_by": "analyst1", "created_at": "…"}],
 "complaints": {"related": 1, "by_status": {"cause_confirmed": 1}, "pending": 0, "unrelated": 1, "needs_review": 0},
 "restricted_notes": "…"}
```
- `causes` と `impact` は detector が書いた形のまま(`racopilot.detector`)。`alarms` は最大 500 件。
- `complaints`: 原因の確定で結び付けた苦情の数(ADR 0012)。`related` はdispute-triage-agentがこの障害の苦情と判定したもので、
  `by_status` はその状態(`cause_confirmed` 確定、`credited` 補償済み、`withdrawn` 確定の取り消し)。`pending` は判定待ち、
  `unrelated` は同じ加入者の別の用件の苦情、`needs_review` は本文に外に出せない値があり人が見るもの。
- `restricted_notes` は `fraud_investigator` にだけ入る。ほかの役割には項目そのものが無い。

### `PUT /incidents/{incident_id}/confirm`(`ra_analyst` / `fraud_investigator`)
```json
{"cause": "tariff"}
```
200: `GET /incidents/{id}` と同じ形(`status` が `open` なら `confirmed` になり、`confirmed_cause` `confirmed_by` が入る)。
確認は `cause_feedback` に残り、原因の順位づけに戻る。`merged` のインシデントは `409 incident_merged`。
- 確定し直し: 確定済みのインシデントにもう一度送ると上書きする。前の確認は `cause_feedback` に残るが(`superseded_at` が付く)、
  順位づけに戻すのはいまの確認だけ。監査記録 `incident_confirmed` の `detail.previous` に前の原因が入る。
- 苦情への連絡(ADR 0012): 影響を受けた加入者の、障害の最初の記録の日以降の苦情(場所に料金があればその料金プランのもの)を
  候補として結び付ける(監査記録 `complaints_linked`、`detail` に候補の数)。`dispute-triage-agent`(`disputes`)が本文で判定し、
  この障害の苦情と判定したものだけを CRM に送る。確定し直しでは原因を書き換え、判定はやり直さない。取り消し
  (`/confirm/withdraw`)では結び付いた苦情を `withdrawn` にし、補償が突き合わせまで済むと `credited` にする。
  インシデントの付かない単発の補償(お客様対応が請求の画面で出すもの)も、別件と明示していなければ(`separate` でない)、
  突き合わせまで済んだ時点で、その加入者の結び付いた苦情を `credited` にする(一括の補償が既払いとして差し引くのと同じ扱い)。

### `POST /incidents/{incident_id}/confirm/withdraw`(`incident.confirm`: `ra_analyst` / `fraud_investigator`)
原因の確定を取り消す(確定が誤りだったが、まだ別の原因は決まらないとき。別の原因が分かっていれば `PUT /confirm` で確定し直す)。
```json
{"reason": "the mediation gap was a test feed"}
```
`reason` は 10〜500 字(必須)。200: `GET /incidents/{id}` と同じ形で、`confirmed_cause` `confirmed_by` が `null` になる。
- `confirmed` は `open` に戻る。是正済み(`mitigated`)は `mitigated` のまま(是正は済んでいる)。
- その確認は原因の順位づけに戻さなくなる。
- 確定していなければ `409 not_confirmed`、閉じていれば `409 illegal_transition`、`merged` は `409 incident_merged`。
- 監査記録: `incident_confirm_withdrawn`(`detail`: `withdrawn` = 取り消した原因、`reason`)。

### `POST /incidents/{incident_id}/close`(`incident.close`: `ra_analyst` / `fraud_investigator`)
人がインシデントを閉じる。承認者は読むだけなので閉じられない。
```json
{"note": "credits reconciled, no new alarms for 24 hours"}
```
`note` は 10〜1000 字(必須)。平文の番号らしいものは伏せてから残す。
200: `GET /incidents/{id}` と同じ形で、`status` が `closed` になり、`closure` が入る。
```json
{"closure": {"closed_at": "…", "closed_by": "analyst1", "resolution": "remediated", "note": "…"}}
```
- `resolution` はサーバが決める: 是正済み(`mitigated`)から閉じたら `remediated`、`open` `confirmed` `cleared` から
  (是正せずに: 誤検知、対処の要らないもの)閉じたら `no_action`。
- 終わっていない是正(`proposed` `approved` `executed`、または取り消しの依頼・承認済みで実行待ち)があると
  `409 adjustment_in_progress`。既に閉じていれば `409 illegal_transition`、`merged` は `409 incident_merged`。
- 監査記録: `incident_closed`(`detail`: `from_status`、`resolution`、`note`)。
- 閉じたものは `GET /incidents?status=closed` で返る(既定の一覧にも入る)。`closure` は閉じていないインシデントでは `null`。
- 閉じたインシデントに detector は触らない。同じ場所でまたアラームが出たら、別のインシデントになる。開き直す API は無い。

### `POST /incidents/{incident_id}/merge`(`incident.merge`: `ra_analyst` / `fraud_investigator`)
このインシデントを `into` にまとめる(別々に検知されたが同じ件だと、人が判断した。例: 重複課金が装置ごとに別のインシデントになった)。
```json
{"into": "INC-0001", "reason": "the file gap on NE_X caused the PP199 over-charges"}
```
`reason` は 10〜500 字。200: まとめ先の `GET /incidents/{into}` と同じ形。
- 開いているアラームをまとめ先に移し、まとめ先の場所(両方に共通の値)・題・件数・原因の順位・影響をその場で数え直す。
  まとめたインシデントは `status: merged`、`merged_into` がまとめ先になる。前にこのインシデントにまとめられていたものも、
  まとめ先を付け替える。
- 検知はこの判断を守る: まとめ直しのたびに、まとめ先のアラームを含むグループを1つにつなぐ(`incident_merge` の表)。
  是正の後に鳴ったアラーム(再発)は、今までどおり別のインシデントになる。
- まとめられるのは、両方が `open` `confirmed` `cleared` のときだけ(それ以外は `409 illegal_transition`)。このインシデントに
  終わっていない是正があれば `409 adjustment_in_progress`。検知がまとめ直しの最中なら `409 bundling_in_progress`
  (まとめ直しは1〜2分かかることがあるので待たない。少し待って同じキーで送り直す)。同じインシデントへは 422。
- 監査記録: `incident_merged`(`object_id` はまとめたインシデント。`detail`: `into`、`alarms_moved`、`reason`)。
- 分けるのは次の `/split`。

### `POST /incidents/{incident_id}/split`(`incident.merge`: `ra_analyst` / `fraud_investigator`)
このインシデントから、条件に合う開いたアラームを別のインシデントに分ける(検知が1つにまとめたが、別の問題だと人が判断した)。
```json
{"control": "RATING_MISMATCH", "dims": {"circle": "CIRCLE03"}, "reason": "CIRCLE03 runs a separate config"}
```
`control`(検査)と `dims`(場所の値。列名 → 値、8 個まで)の少なくとも片方。合うのは、検査が同じで、`dims` の値が全部同じアラーム。
`reason` は 10〜500 字。200: `{"from": 元のインシデント, "into": 分けた先のインシデント}`(どちらも `GET /incidents/{id}` の形)。
- 分けた先は新しい ID で `open`。場所は `dims`。元と分けた先の題・件数・原因の順位・影響をその場で数え直す。
- 検知はこの判断を守る: まとめ直しのたびに、条件に合う開いたアラームをグループから抜き出し、決まりごとに1つのグループにする
  (`incident_split` の表。新しく鳴った合うアラームも分けた先に入る)。まとめた決まり(`/merge`)より後に効く。
- 元が `open` `confirmed` のときだけ(それ以外は `409 illegal_transition`)。合うアラームが無い → `422 no_matching_alarms`、
  全部が合う(元が空になる)→ `422 would_empty_incident`。終わっていない是正があれば `409 adjustment_in_progress`、
  検知のまとめ直しの最中は `409 bundling_in_progress`。
- 監査記録: `incident_split`(`object_id` は元。`detail`: `into`、`match`、`alarms_moved`、`reason`)。
- まとめ・分けを取り消す API は無い(逆の操作をする)。

### `POST /incidents/{incident_id}/restricted-notes`(`incident.restricted_notes`: `fraud_investigator` だけ)
不正調査のメモに1件足す。追記だけで、ほかの人の書いた分は書き換えない・消せない。
```json
{"text": "dealer D-91 sold 40 SIMs to one buyer within an hour"}
```
`text` は 10〜4000 字。平文の番号らしいものは伏せてから残す。
200: `{"incident_id": "INC-0001", "restricted_notes": "…\n\n[2026-12-15T10:04Z fraud1] dealer D-91 sold …"}`
(メモの全文。1件ずつ `[時刻 利用者]` で始まり、空行で区切る)。`GET /incidents/{id}` の `restricted_notes` も同じ文になる。
- 検索の文書 `fraud:<incident_id>`(`fraud_note`、restricted)も同じ全文に書き直し、索引に入れ直させる。`search.restricted` を
  持たない人の検索には出ない。
- `merged` は `409 incident_merged`。ほかの役割は 403(理由は返さない)。
- 監査記録: `restricted_note_added`(`detail` は `length` だけ。監査記録を読む人は不正調査のメモを読めないので、中身は書かない)。

### `GET /incidents/{incident_id}/impact?top=20`
分析用のストアで、いまの検査結果から数え直す。LLM は使わない。
```json
{"incident_id": "INC-0001", "status": "open",
 "stored": {"subscribers": 13, "amount_over": 260.0, "amount_under": 0.0, "estimated": false},
 "live": {"subscribers": 13, "amount_over": 260.0, "amount_under": 0.0, "findings": 13,
          "by_circle": [{"circle": "CIRCLE07", "subscribers": 13, "amount_over": 260.0, "amount_under": 0.0}]},
 "affected_total": 13,
 "top_subscribers": [{"sub_token": "98XX-CIRCLE07-SUB_…", "circle": "CIRCLE07", "findings": 1,
                      "amount_over": 20.0, "amount_under": 0.0}],
 "computed_at": "…"}
```
`stored` はインシデントに書いてある値、`live` は数え直した値(アラームが無ければ `null`)。
`live` と `top_subscribers` の中の項目は `AnalyticsStore.impact` / `affected_subscribers` の形のまま。
`top_subscribers` は取りすぎの大きい順の上位だけ。全員は次の `/affected` でたどる。

### `GET /incidents/{incident_id}/affected?after=&limit=500&order=token`(`impact.read`: 分析の役割と承認者)
影響を受けた加入者の**全員**を、ページ送りでたどる。`limit` 1〜5000。並びは `order` で選ぶ。
- `order=token`(既定): トークンの順。書き出し(全員を漏れなく)のための読み方。
- `order=amount`: 取りすぎの大きい順(同じ額はトークンの順)。画面で大きい人から見るための読み方。続きは
  `after` と `after_amount` の両方に、応答の `next_after` と `next_after_amount` を入れる(片方だけは 422 `invalid_cursor`)。
  たどる間に額が変わった加入者は、抜けるか重なることがある(全員を確かに書き出すときは `token` を使う)。
最初は `after` を付けずに呼び、応答の `next_after` を次の `after` に入れて、`next_after` が `null` になるまで繰り返す。
```json
{"incident_id": "INC-0001", "status": "open", "total": 13,
 "items": [{"sub_token": "98XX-CIRCLE07-SUB_…", "circle": "CIRCLE07", "amount_over": 20.0, "amount_under": 0.0,
            "findings": 1, "first_over_at": "2026-12-12T06:15:00Z"}],
 "next_after": "98XX-CIRCLE07-SUB_…"}
```
- `first_over_at`: その加入者で最初に取りすぎた記録の時刻(取りすぎが無ければ `null`)。一括の補償は、これを対象ごとに控え、
  executor が送る前に「その時の持ち主が今の持ち主か」を台帳で確かめるのに使う。
- 分析用のストアで、いまの検査結果から数える(`/impact` の `live` と同じ母集団)。`total` はその時点の人数。
- 並びをトークンにするのは、たどっている間に額が変わっても、抜けも重なりも出さないため。たどる間に新しく増えた加入者は、
  まだ通っていない位置にあれば入る。
- 件数がちょうど `limit` で割り切れるときは、最後に空の `items` と `next_after: null` が返る。

### `GET /incidents/{incident_id}/alarms?after=&limit=200`(`incident.read`)
インシデントのアラームの**全部**を、アラーム ID の順にページ送りでたどる。`limit` 1〜1000。
詳細(`GET /incidents/{id}`)の `alarms` は時刻の順の 500 件までなので、それより多い件でもこちらで全部を見られる。
```json
{"incident_id": "INC-0001", "total": 164, "items": [{"alarm_id": "…", "control": "RATING_MISMATCH", "…": "…"}],
 "next_after": "…"}
```
- `items` の1件は詳細の `alarms` と同じ形。`total` は開いたもの・消えたものを合わせた数。
- 続きは `next_after` を次の `after` に入れて、`null` になるまで。
- `after` は加入者のトークンの形でないと 422。インシデントが無ければ 404。

### `GET /degree/watches`(程度側。分析の役割)
程度側で見るもの(見るもの、軸、物差し)と、比べ方の周期。`measure_axes` にある見るものは、そこに書いた軸でだけ出す
(利用記録の人数は、値の多い軸では持たない。`racopilot.degree.cache.COUNTED`)。
```json
{"watches": [{"watch": "usage", "axes": ["all", "ne_token", "partner_id", "cell_cluster", "service", "circle"],
              "measures": ["records", "quantity", "subscribers", "lag_seconds"],
              "measure_axes": {"subscribers": ["all", "partner_id", "service", "circle"]}},
             {"watch": "files", "axes": ["all", "ne_token", "stream", "partner_id"], "measures": ["files", "declared_records"]},
             {"watch": "recharge", "axes": ["all", "channel", "circle"], "measures": ["recharges", "amount", "subscribers"]},
             {"watch": "log", "axes": ["all", "ne_token", "level", "ne_level", "event", "component"], "measures": ["events"]},
             {"watch": "settlement", "axes": ["all", "partner_id"], "measures": ["lines", "record_count", "settled_amount"]}],
 "bases": ["day", "week"]}
```

### `GET /degree/tables?end=&width_minutes=60&as_of=&watch=&measure=&axis=&rank_by=&limit=20`(程度側。分析の役割)
見るもの × 軸 ごとに、`[end - width, end)` の値を、前の日・前の週の同じ曜日の同じ幅と比べて並べる。表は持たず、
問い合わせの時に作る(利用記録はファイルごとの部品から、ほかは生の記録から)。線は引かない。

- `end` の既定はいま。`as_of`(いつの時点までに届いていた分で比べるか)の既定は `end`。過去の側は、同じだけ前の
  時点までに届いていた分を使う(ふだん遅れて届く装置を「少ない」と見せない)。
- 過去の回数は、ストアにある分の全部。幅が比べ方の周期より長い比べ方は外す(全部外れたら 422)。
- `rank_by` の既定は、使える比べ方の最後(`week`)。並びは、その比べ方の離れ方の大きい順。

```json
{"end": "2026-11-23T10:30:00Z", "width_seconds": 3600.0, "as_of": "2026-11-23T10:30:00Z",
 "bases": ["day", "week"], "rank_by": "week", "periods": {"usage": {"day": 21, "week": 3}},
 "tables": [{"watch": "usage", "measure": "records", "axis": "ne_token", "values": 4,
             "rows": [{"value": "NE2", "now": 0.0,
                       "day":  {"past": [96, 95, …], "median": 96.0, "min": 48.0, "max": 97.0, "pct": 0.0,
                                "ratio": 0.0, "z": -12.1, "beyond": false},
                       "week": {"past": [96, 95, 97], "median": 96.0, "min": 95.0, "max": 97.0, "pct": 0.0,
                                "ratio": 0.0, "z": -43.2, "beyond": false}}]}]}
```
物差し: `median` `min` `max` は過去の値。`z` は過去の中央からの離れ方を過去のばらつき(中央からの絶対差の中央。
それが 0 なら平均の絶対差)で割ったもの。`pct` は過去のうち、いまより小さいものの割合。`ratio` はいま ÷ 中央。
`beyond` は、過去が全部同じ値なのにいまだけ違う(この時 `z` は null)。過去が2回未満の比べ方は `past` だけ。

## 4. 加入者

### `GET /subscribers/{sub_token}/bill?date_from=&date_to=&rows=200`
期間を省くと、いちばん新しい記録の日までの7日間。期間は最長 31 日。`rows` は明細の件数(0〜1000)。
```json
{"sub_token": "98XX-CIRCLE07-SUB_…", "circle": "CIRCLE07",
 "period": {"from": "2026-12-06T00:00:00+00:00", "to": "2026-12-13T00:00:00+00:00"},
 "usage_summary": [{"service": "data", "rating_group": "default", "tariff_id": "PP199", "unit": "KB",
                    "count": 1, "quantity": 2048.0, "amount": 30.0, "unrated": 0}],
 "totals": {"usage_records": 3, "charged_amount": 32.4, "recharge_count": 3, "recharged_amount": 269.0,
            "findings": 2, "overcharged": 21.2, "undercharged": 0.0},
 "recharges": [{"recharge_id": "R-1", "ts": "…", "channel": "retail", "amount": 199.0,
                "balance_before": 10.0, "balance_after": 209.0}],
 "findings": [{"finding_id": "F-1", "control": "RATING_MISMATCH", "ref_type": "usage", "ref_id": "U-1",
               "event_time": "…", "expected": 10.0, "actual": 30.0, "delta": 20.0, "tariff_id": "PP199"}],
 "cell_clusters": [{"cell_cluster": "C-118", "count": 3}],
 "usage": [{"record_id": "U-1", "service": "data", "rating_group": "default", "unit": "KB", "start_time": "…",
            "quantity": 2048.0, "tariff_id": "PP199", "rated_amount": 30.0, "cell_cluster": "C-118",
            "partner_id": null}],
 "usage_truncated": false,
 "credits": [{"adjustment_id": "…", "scope": "bulk", "incident_id": "INC-0001", "status": "proposed", "created_at": "…",
              "amount": 30.0, "netted": 20.0, "state": "pending", "separate": false, "live": true}],
 "complaints": [{"complaint_id": "C-100", "incident_id": "INC-0001", "cause": "tariff", "status": "cause_confirmed",
                 "related": true, "related_reason": "…", "updated_at": "…", "received_on": "2026-12-12"}]}
```
- `complaints`: この加入者の苦情のうち、原因の確定したインシデントに結び付いたもの(ADR 0012)。`related` はdispute-triage-agentの
  判定(`true` この障害の苦情、`null` 判定待ち。別の用件と判定したものは入らない)。`cause` は確定した原因、`status` は
  `cause_confirmed` / `credited` / `withdrawn`。お客様対応が「原因は確定した、補償は済んだ」と答えるのに使う。
- `credits`: この加入者への補償(単発も一括も、新しい順に 50 件まで)。お客様対応が「個別に返すか、一括の補償に任せるか」を決めるのに
  使う。`amount` はこの加入者に払う額、`netted` は一括が差し引いた単発の額、`live` は払う(払った)ものか(却下・取り消し・失敗でない)。
  是正の理由・根拠・ほかの対象は入らない。`incident_id` は ID だけ(お客様対応はインシデントを読めない)。
- `care_agent` は担当の circle の加入者だけ。トークンに書いてある circle と、ストアに記録されている circle の両方で確かめる。
- `partner_agent` `retail_agent` は 403。
- 位置は `cell_cluster` まで。セル、端末、IMSI のトークンは返さない。

### `GET /subscribers/{sub_token}/recharges?date_from=&date_to=`(契約への追加)
```json
{"sub_token": "…", "period": {"from": "…", "to": "…"}, "total_amount": 50.0, "truncated": false,
 "recharges": [{"recharge_id": "R-2", "ts": "…", "channel": "partner", "amount": 50.0,
                "balance_before": 10.0, "balance_after": 60.0}],
 "channel": "partner"}
```
`partner_agent` `retail_agent` には自分の経路の分だけが返り、`channel` が入る。ほかの役割には `channel` の代わりに
`findings`(チャージについての検査結果。`bill` の `findings` と同じ形)が入る。

### `POST /subscribers/{sub_token}/explain`
```json
{"question": "Why was Rs 30 deducted?", "date_from": "2026-12-06", "date_to": "2026-12-12", "session_id": null}
```
すべて省ける(`{}` でよい)。`session_id` を渡すと、その会話の続きとして答える(別の加入者の会話なら `409 session_scope_mismatch`)。
200: 5章の「copilot の応答」に、次が加わる。
```json
{"bill": {"period": {}, "totals": {}, "usage_summary": [], "findings": []}}
```
LLM が使えないときも 200 で、`degraded: true` の決まった形の説明が返る。

## 5. 検索、料金、copilot

### `GET /search?q=&kind=&plan=&circle=&date_from=&date_to=&limit=10`
`q` は 2〜300 文字。`kind`: `tariff_clause|complaint|incident|fraud_note`。
```json
{"mode": "hybrid",
 "results": [{"doc_id": "tariff:PP199:v2:c3", "kind": "tariff_clause", "title": "…", "snippet": "…(400文字まで)",
              "plan": "PP199", "circle": null, "doc_date": "2026-11-01", "source_ref": "PP199_v2.pdf p.2 §3",
              "score": 0.71}]}
```
- 検索は `racopilot.search` の `HybridSearch` 1つだけ。`mode` はそれが返した値(`hybrid`、またはベクトルの索引が使えないときの `keyword`)。
- `plan` / `circle` で絞ると、その値の文書に加えて、plan / circle を持たない文書(全体に共通のタリフの条項など)も返る。
- `fraud_note` と `restricted` の文書は、`fraud_investigator` 以外には返らない。索引の結果を、ストアの文書で確かめ直してから返す。
- `care_agent` には、タリフの条項と、担当の circle の苦情だけが返る。
- `q` に平文の番号・メールアドレスなどらしいものがあると `422 clear_identifier_in_query`(監査記録に `leakage_blocked`)。

### `GET /tariffs/changes?days=7`
```json
{"days": 7, "as_of": "…",
 "changes": [{"change_id": 2, "tariff_id": "PP199", "kind": "config_release", "version": "3",
              "changed_at": "…", "source": "NE_…", "detail": {}, "tariff_name": "Smart Pack 199"}]}
```
`kind`: `document|config_release|rollback`。新しい順。`days` は 1〜90。

### `GET /tariffs/{tariff_id}/document?version=&at=`(`tariff.read`)
タリフ文書の全文。料金表と条項を、文書の順(料金表、条項の番号順)に返す。`version`(`tariff_change` の `document` の版)か、
`at`(日付。その日の終わりまでに効力の始まった最新の版 = その日に効いていた版)のどちらか。省けば最新の版。両方は 422。
```json
{"tariff_id": "PP199", "version": "2", "doc_version": "2", "name": "Smart Pack 199", "effective_from": "2026-11-01T00:00:00Z",
 "source_doc": "PP199_v2.pdf", "circles": ["CIRCLE07", "CIRCLE03"], "pack_price": 199.0,
 "rates": [{"service": "data", "rating_group": "default", "unit": "KB", "unit_size": 1024, "price_per_unit": 5.0}],
 "zero_rated_groups": ["zr-edu"],
 "sections": [{"doc_id": "tariff:PP199:v2:rates", "title": "… rate table", "body": "…", "source_ref": "PP199_v2.pdf p.1 rate table"},
              {"doc_id": "tariff:PP199:v2:c3", "title": "… clause 3", "body": "…", "source_ref": "PP199_v2.pdf p.2 §3"}],
 "versions": [{"version": "2", "effective_from": "…"}]}
```
- `sections[].doc_id` は、検索の結果と copilot の引用の `doc_id` と同じ。引用から開いた条項を全文の中で示すのに使う。
- 文は取り込みのときに掃除したもの(検索・copilot に渡すものと同じ)。PDF の原本は返さない。
- 版が無い・その日に効いていた版が無い → 404。
### `POST /copilot/sessions`
```json
{"scope_type": "incident", "scope_id": "INC-0001"}
```
`scope_type`: `incident|subscriber`。会話は1つのインシデントか、1人の加入者に結び付く。
201:
```json
{"session_id": "0b0e9d4e-…", "scope_type": "incident", "scope_id": "INC-0001", "created_at": "…",
 "llm_available": true, "agent": "revenue_assurance"}
```
- `agent`: 答えるエージェント。会話の範囲で決まる(ADR 0013): 加入者は `billing_inquiry`(請求の問い合わせ)、インシデントは
  `revenue_assurance`(収益保証)。エージェントごとに指示、使える道具、モデルが違う。権限は役割で決まり、エージェントでは変わらない。

### `POST /copilot/sessions/{session_id}/messages`
```json
{"message": "What is the root cause?"}
```
200(copilot の応答):
```json
{"session_id": "…", "message_id": 12,
 "answer": "The data session was charged Rs 30.00 where the tariff gives Rs 10.00 [cite:finding:F-1].",
 "citations": [{"id": "finding:F-1", "type": "finding", "label": "検査結果 RATING_MISMATCH",
                "ref_id": "U-1", "sub_token": "…"},
               {"id": "doc:tariff:PP199:v2:c3", "type": "tariff_clause", "label": "Smart Pack 199 §3 Data charges",
                "source_ref": "PP199_v2.pdf p.2 §3", "doc_id": "tariff:PP199:v2:c3"}],
 "degraded": false, "degraded_reason": null, "abstained": false, "blocked": false,
 "tool_calls": [{"name": "get_usage_summary", "status": "ok"}],
 "agent": "billing_inquiry", "model": "gpt-6-luna", "escalated": false}
```
- `agent` `model`: 答えたエージェントと、最後に呼んだ LLM のモデル(縮退の答えでは、その前に呼んだもの。呼ばなかったら `null`)。
  `escalated: true` は、請求の問い合わせの答えが引用の確かめに2回落ちたので、`RA_AGENT_MODEL` で最初から答え直したもの。
- `answer` の中の `[cite:ID]` は、必ず `citations` の `id` のどれかに対応する。対応しない引用のある回答は捨てて作り直す。
  `citations[].type`: `usage_summary|usage_record|recharge|finding|tariff_clause|complaint|incident|fraud_note|alarm|tariff_change|traffic_aggregate|adjustment`
  (検索で得た文書は、その文書の `kind`)。
  `id`、`type`、`label` は必ずあり、そのほかの項目(`source_ref`、`doc_id`、`ref_id` など)は種類による。
- `abstained: true`: 根拠が足りない、または役割では答えられないので、答えを控えた(`answer` に理由)。
  引用の無い「控えた」答えは、理由だけの短い文(400 文字まで、金額・量・割合なし)に限る。それを超えるものは捨てる。
- `degraded: true`: LLM を使わずに、記録から決まった形で作った答え。`answer` は「【縮退モード】」で始まる。
  `degraded_reason`: `no_api_key`、`citation_validation_failed`、`too_many_rounds`、`too_many_tool_calls`、`max_tokens`、`deadline`、
  または LLM の失敗の種類(`timeout`、`connection`、`http_529` など)。
- `blocked: true`: 入力、LLM に送る文、LLM の答えのどれかに、マスクされていない識別子らしいものがあったので止めた
  (監査記録に `leakage_blocked`)。`answer` は決まった文。
- `tool_calls[].status`: `ok|denied|invalid_input|error`。ツールの権限は、利用者の役割でサーバが判定する。
  `tool_calls[].opening: true` は、LLM に聞く前にサーバが動かした、会話の範囲の中心のツール(インシデントなら状況、
  加入者なら利用の集計とチャージの履歴)。利用者の役割で権限のあるものだけを動かす。
- 是正: copilot は説明と勧めまでで、勧めは答えの文に書く。提案も承認も実行もしない(ADR 0014)。提案は画面の欄から人が
  `POST /adjustments` で出す。
- 外から来た文: ツールの結果の文字列のうち、この仕組みのコードが書いたもの以外の全部(苦情・過去のインシデント・調査メモの
  本文、タリフの条項と名前、変更の出どころと詳細、インシデントの題、原因の根拠の文、確認された原因など)は、
  `<untrusted_data>` で包んで渡し、中の指示に従わないよう指示する。ID・区分の語・日時・数字(空白を含まない 64 文字までの並び)
  だけの結果(利用の集計、チャージ、検査結果、料金表の数字)は包まない。
- 料金表の数字: 加入者の利用の集計(`get_usage_summary`)に、集計に出てきた料金プランの料金表の数字(`rate_cards`。単価、
  単位、パックの値段、無料の区分。引用の種類は `tariff_rates`)を添える。条項の文言が要るときだけ `lookup_tariff` を呼ぶ。
- 結び付いた苦情: copilot は加入者の利用の集計(`get_usage_summary`)で、その加入者の苦情のうち原因の確定したインシデントに
  結び付いたもの(`linked_complaints`。`matched` は `related` か `pending_review`)を見て、確定した原因と補償の状態を答える。
  インシデントの状況(`get_incident_status`)には、結び付いた苦情の数(`linked_complaints`)が入る。
- 既にある補償: copilot は加入者の利用の集計(`get_usage_summary`)で、その加入者への生きている補償(`existing_credits`。
  単発も一括も)を見て、答えの文で考慮する(覆われていればもう勧めない。足りない分だけを勧める)。
  その加入者を含む生きている一括の補償があれば、copilot は単発の補償を勧めない(`POST /adjustments` の
  `covered_by_bulk_credit` と同じ判定。別件として出せるのは人だけで、copilot は `separate` を付けない)。

### `GET /copilot/sessions/{session_id}`(契約への追加)
```json
{"session_id": "…", "scope_type": "incident", "scope_id": "INC-0001", "created_at": "…",
 "messages": [{"message_id": 11, "role": "user", "created_at": "…", "text": "…"},
              {"message_id": 12, "role": "assistant", "created_at": "…", "text": "…", "citations": [],
               "degraded": false, "abstained": false}]}
```
会話は作った本人だけが開ける。

`?context=true` を付けると、答えごとに `context` が加わる。その回に LLM へ渡したツールの結果(呼び出しと、渡したとおりの
中身)で、何を見てその答えを書いたかを後から確かめるためのもの(評価の「根拠への忠実さ」もこれと比べる)。中身は
本人の権限でツールが返し、マスクと外に出す文の検査を通ったものだけ。止めた回(`blocked`)は残さないので `[]`。
```json
{"message_id": 12, "role": "assistant", "text": "…", "context": [
   {"tool": "get_incident_status", "input": {"incident_id": "INC-0001"}, "output": {"incident_id": "INC-0001", "…": "…"}}]}
```

## 6. 是正

状態は次のものだけ。ほかの移り方は `409 illegal_transition`。

    proposed → approved | rejected
    approved → executed → reconciled → reversed
    approved → failed        OCS が断り(4xx)、何も実行されなかった。ここで終わり(`failure` に操作と HTTP の状態)
    executed → reversed      一部だけ実行できた補償を、実行できた分について取り消す

`status`: `proposed|approved|rejected|executed|reconciled|reversed|failed`。

### `POST /adjustments`
共通の項目: `kind`、`scope`、`reason`(10〜1000 文字)、`rollback_plan`(10〜1000 文字)、`evidence`(1〜20 件。`{"type","ref","note"}`)。

| kind / scope | 要る項目 |
|---|---|
| `credit` / `single` | `sub_token`、`amount`、(`separate`: インシデントの取りすぎとは別件なら `true`。既定 `false`) |
| `credit` / `bulk` | `incident_id`、`amount_mode`(`fixed` なら `amount` を全員に、`overcharged` なら各加入者の取りすぎた額) |
| `tariff_rollback` / `bulk` | `tariff_id`、`to_version`、(`incident_id`) |
| `settlement_hold` / `single` | `partner_id`、`usage_date`、(`incident_id`) |

```json
{"kind": "credit", "scope": "bulk", "incident_id": "INC-0001", "amount": 50, "amount_mode": "fixed",
 "reason": "Rs 50 to every subscriber over-charged by the PP199 tariff error",
 "rollback_plan": "reverse each credit by its OCS credit id",
 "evidence": [{"type": "incident", "ref": "INC-0001", "note": ""}]}
```
201(是正の形):
```json
{"adjustment_id": "7f0c…", "kind": "credit", "scope": "bulk", "subscriber_count": 13, "total_amount": 650.0,
 "requested_by": "analyst1", "approved_by": [], "status": "proposed", "incident_id": "INC-0001",
 "reason": "…", "params": {"amount": "50", "amount_mode": "fixed"}, "evidence": [], "rollback_plan": "…",
 "created_at": "…", "updated_at": "…", "executed_at": null, "reconciliation": null,
 "approvals": [{"approver": "ops1", "role": "approver_ops", "decision": "approved", "comment": "", "decided_at": "…"}],
 "required_approvals": ["approver_ops", "approver_finance"], "missing_approvals": ["approver_ops", "approver_finance"],
 "item_states": {"pending": 13, "done": 0, "failed": 0, "held": 0, "reversed": 0},
 "item_issues": {"failed": {}, "held": {}},
 "reversal_requested": false, "reversal": null, "needs_attention": false, "failure": null}
```
- `reversal`: 取り消しの依頼があるとき
  `{"state": "requested|approved|done", "requested_by": "…", "reason": "…",
    "approvals": [{"approver": "…", "role": "…", "comment": "", "decided_at": "…"}],
    "required_approvals": […], "missing_approvals": […]}`。無ければ `null`。
- `needs_attention: true`: 実行が止まり、人の確認を待っている(補償の一部が失敗した、突き合わせが合わない、想定外の失敗が続いた)。
  executor は自動では触らない。`/retry` か、実行できた分の取り消しで進める。
- `item_states.held`: 加入者台帳で今の持ち主を確かめられず、送らなかった対象(補償だけ)。番号は解約のあと別の人に割り当て直され、
  トークンは番号から作るので、持ち主が替わっても同じになる。そのため executor は送る前に台帳(`subscriber_profile`)を見て、
  次のどれかなら送らずに `held` にする。理由は対象ごとの `held_reason` と、`reconciliation.held_sample` にある。
  - `deactivated`: 解約した番号(最新の台帳に無い)
  - `holder_changed`: 今の持ち主の開通日が、最初に取りすぎた記録の日以降(取りすぎたのは前の持ち主かもしれない)。一括の補償だけ
  - `not_in_ledger`: 台帳に無い
  保留が1件でもあれば `needs_attention` になる。台帳を直してから `/retry` すると、もう一度確かめて送る。
- `item_issues`: 失敗(`failed`)と保留(`held`)の対象の、理由ごとの件数。例 `{"failed": {"ocs_not_found": 14, "not_in_vault": 1},
  "held": {"deactivated": 2}}`。一覧の頭に「なぜ失敗したか」を出し、やり直すか取り消すかを決めるのに使う。
  対象ごとの理由は、対象の行の `failure`(`{"reason", "http_status"}`、失敗した対象だけ。ほかは `null`)と `held_reason`。
  失敗の理由: `not_in_vault`(保管庫で番号に戻せない)、`ocs_not_found`(OCS がその番号を知らない。404)、`ocs_conflict`(409)、
  `ocs_rejected`(422)、`ocs_refused`(そのほかの 4xx)、`no_credit_ref`(OCS が補償の ID を返さなかった)、`unknown`(この記録を
  始める前に失敗したもの)。OCS の応答の本文は残さない(番号が書き返されうる)。`/retry` で `pending` に戻すと理由は消える。
- `failure`: `status: "failed"` のとき `{"operation": "rollback_tariff", "http_status": 404}`。
- `params.overlaps_with`: 同じインシデント・同じ加入者に、生きているほかの補償があるとき、その是正の ID(単発だけ)。
- 一括の補償の対象は、インシデントのアラームが指す検査結果から、分析用のストアで決める(加入者の一覧は受け取らない)。
- 単発の補償の `required_approvals` は `["approver_ops|approver_finance"]`(どちらか1人)。
- 上限は `approval_limit` の表(役割 × 提案/承認 × 種類 × 単発/一括。1人あたりと合計)。行が無い組み合わせはできない。
  上限を超える・行が無い → 403。
- 1加入者あたりの上限は、同じインシデント(インシデントなしどうしも同じ扱い)の、生きている(`rejected` `reversed` `failed` でなく、
  対象が失敗・取り消し済みでない)ほかの補償と合わせた額に効く。提案のときも、承認のときも同じ。小分けにして上限をくぐれない。
- 一括の補償は、同じインシデントの同じ加入者に生きている補償が既にあると `409 overlapping_adjustment`。
- **単発と一括の重なり**(お金を二重に払わないため。迷うときは払いすぎない側に倒し、人が明示すれば通す):
  - 一括が先: その加入者を含む生きている一括の補償があると、単発は `409 covered_by_bulk_credit`(本文の `message` に一括の
    是正の ID)。`separate: true`(別件: お詫び、別の問題の補償など)なら通り、重なっている一括の ID が `params.overlaps_bulk`
    に入る。承認のときも確かめ直す(提案の後に一括が出ていれば、`separate` でない単発は `409 covered_by_bulk_credit` で承認できない。
    その一括が却下されれば承認できる)。
  - 単発が先: 一括の補償は、各加入者に既に払う単発の補償(承認済み以降、インシデントなし、`separate` でないもの)を1人あたりの額
    から差し引く。差し引いた額は対象ごとの `netted`、まとめは `params.netted`
    `{"subscribers": 1, "amount": "20.00", "excluded": 0, "against": ["<単発の是正の ID>"]}`。差し引いて 0 以下になる加入者は
    対象から外す(`excluded`)。提案のままの単発は差し引かない(上の決まりで、その単発の承認が止まる)。
  - 補償の提案と単発の承認の確かめは1本に並ぶ(同時に出しても、互いを見ずに通らない)。
- 料金の巻き戻しの `to_version` は、`tariff_change` に記録のある設定の版(`config_release` / `rollback`)か、番号が整数なら
  記録にあるいちばん新しい版より小さい番号だけ。それ以外は `422 unknown_tariff_version`。
- `reconciliation`(突き合わせの結果)は実行のあとに入る。どの種類にも `kind`、`checked_at`、`clean`(食い違いが無い)がある。
  - 補償: `items_total`、`items_done`、`items_failed`、`amount_requested`、`amount_credited`(金額は文字列)、`mismatched`、
    `mismatched_sample`、`failed_sample`(トークン。20 件まで)。OCS の記録と1件ずつ比べた結果。
  - 巻き戻し: `tariff_id`、`expected_version`、`actual_version`、`previous_version`。
  - 精算の保留: `partner_id`、`usage_date`、`hold_ref`。

### `GET /incidents/{incident_id}/credit-preview?amount_mode=fixed&amount=`(一括の補償を提案できる役割)
一括の補償を提案する前に、実際の対象(取りすぎた加入者)の人数と合計を、`POST /adjustments` と同じ計算で数える。何も書かない。
```json
{"incident_id": "INC-0001", "amount_mode": "fixed", "amount": 50.0,
 "overcharged_subscribers": 13, "subscriber_count": 13, "total_amount": 630.0, "max_per_subscriber": 50.0,
 "netted": {"subscribers": 1, "amount": "20.00", "excluded": 0, "against": ["…"]},
 "overlapping_adjustments": [], "within_my_limit": true, "limit_reason": null}
```
- `overcharged_subscribers`: インシデントで取りすぎになった加入者(取り漏れだけの加入者は入らない)。`subscriber_count`: そこから
  既に払った単発の補償を差し引いて、払う人が残った数。`netted` は差し引きのまとめ(無ければ `null`)。
- `overlapping_adjustments`: 同じインシデントの、生きている一括の補償(あれば提案は `409 overlapping_adjustment`)。
- `within_my_limit`: 自分の役割の上限(`approval_limit` の提案の行)に収まるか。収まらなければ `limit_reason` が
  `limit_exceeded` か `no_limit_for_role`。
- `amount_mode=fixed` で `amount` が無ければ `422 invalid_proposal`、取りすぎの加入者がいなければ `422 no_affected_subscribers`。
- 一括の補償の上限の行が無い役割は、インシデントがあってもなくても `403`(`reason: no_limit_for_role`)。提案の役割が無ければ `403`。
- 提案までの間に検査結果が増えれば、提案のときの数は変わりうる(提案の応答の `subscriber_count` `total_amount` が正)。

### `GET /adjustments?status=&incident_id=&limit=50&offset=0`
`{"items": [是正の形], "limit": 50, "offset": 0}`。`care_agent` には自分が出した分だけが返る。

### `GET /adjustments/{adjustment_id}?items=100`(契約への追加)
是正の形に、`items`(0〜1000 件)が加わる。
```json
{"items": [{"sub_token": "…", "amount": 50.0, "batch_no": 0, "state": "done", "held_reason": null, "netted": 0.0, "failure": null}]}
```

`items` は最初の 1000 人まで。全員は次の `/items` でたどる。

### `GET /adjustments/{adjustment_id}/items?after=&limit=1000&state=`
是正の対象の**全員**を、トークンの順にページ送りでたどる。`limit` 1〜5000。`state`: `pending|done|failed|held|reversed`(省くと全部)。
たどり方は `/incidents/{id}/affected` と同じ(`next_after` が `null` になるまで)。読める人は `GET /adjustments/{id}` と同じ
(全部を読める役割か、提案した本人)。
```json
{"adjustment_id": "…", "subscriber_count": 13,
 "item_states": {"pending": 0, "done": 12, "failed": 1, "held": 0, "reversed": 0},
 "item_issues": {"failed": {"ocs_not_found": 1}, "held": {}},
 "items": [{"sub_token": "98XX-CIRCLE07-SUB_…", "amount": 50.0, "batch_no": 0, "state": "done", "held_reason": null, "netted": 0.0, "failure": null}],
 "next_after": null}
```
対象は提案のときに決まり、増えも減りもしない(`state` だけが動く)。

### `POST /adjustments/{id}/approve` / `POST /adjustments/{id}/reject`
```json
{"comment": "checked the finding"}
```
200: 是正の形。
- 提案した本人は承認できない(承認の役割を持っていても 403)。
- 一括の補償と料金の巻き戻しは、`approver_ops` と `approver_finance` の、別々の2人が要る。1人目のあとは `status` は `proposed` のまま、
  `missing_approvals` に残りの役割が入る。同じ役割の2人目、同じ人の2回目は 403。
- 承認がそろうと `approved` になり、executor が実行する(応答を返したあと)。進み具合は `GET /adjustments/{id}` の `status` と `item_states` で見る。
- 却下は `proposed` のものだけ。

### 取り消し: `POST /adjustments/{id}/reverse` → `POST /adjustments/{id}/reverse/approve`
取り消しは、元の是正と同じ承認が要る。依頼だけでは何も動かない。

1. `POST /adjustments/{id}/reverse`(`ra_analyst` `fraud_investigator` `approver_ops` `approver_finance`)
   ```json
   {"reason": "credit issued for the wrong incident"}
   ```
   202: 是正の形(`reversal.state: "requested"`、`reversal_requested: true`)。`status` は変わらない。
   - `reconciled` のものと、`executed` のまま止まっている補償(実行できた分がある)だけ。ほかは `409 illegal_transition`。
   - 既に依頼がある → `409 reversal_in_progress`。
2. `POST /adjustments/{id}/reverse/approve`(`approver_ops` `approver_finance`)本文 `{"comment": ""}`
   200: 是正の形。
   - 依頼した本人は承認できない(403)。同じ人の2回目、同じ役割の2人目も 403。
   - 要る役割は元の是正と同じ(一括の補償と料金の巻き戻しは ops と finance の別々の2人、単発はどちらか1人)。
   - 役割ごとの上限は、取り消す額(実行できた分の、1人あたりと合計)に効く。
   - そろうと `reversal.state: "approved"` になり、executor が OCS で取り消して `reversed` になる(応答を返したあと)。
     終わると `reversal.state: "done"`。
   - 依頼が無い → `409 illegal_transition`。
3. `POST /adjustments/{id}/reverse/reject`(`approver_ops` `approver_finance`)本文 `{"comment": ""}`
   200: 是正の形(`reversal: null`)。是正は元の状態のまま残る。

OCS での取り消しに失敗すると、依頼は消え(`reversal: null`)、監査記録に `adjustment_reversed` / `error` が残る。直してから、
依頼と承認をやり直す。
精算の保留(`settlement_hold`)の取り消しは、止めた精算を解くこと(相手先が出し直した、照合の差が解けた)。依頼と承認は補償と同じで、
executor が OCS に保留を解かせる(`POST /settlement-holds/{hold_ref}/release`)。終わると是正は `reversed`、インシデントが
`mitigated` なら `open` か `confirmed` に戻る。保留の参照(`reconciliation.hold_ref`)が無い、OCS が断った → 上の形で失敗する。

### `POST /adjustments/{id}/retry`(`approver_ops` `approver_finance`)
本文 `{"comment": "vault entry restored"}`。202: 是正の形。
- 失敗した対象(`item_states.failed`)と保留の対象(`item_states.held`)を `pending` に戻し、`needs_attention` を消して、executor にもう一度送らせる。
  OCS のキーは是正と加入者で決まるので、前に実は届いていた分が2回足されることは無い。
- `approved` / `executed` で、失敗した対象があるか `needs_attention` のものだけ。ほかは `409 illegal_transition`。
  取り消しの依頼がある間は `409 reversal_in_progress`。`failed` の是正はやり直せない(新しく提案する)。

## 7. マスクの解除

### `POST /unmask`
```json
{"token": "98XX-CIRCLE07-SUB_I4LO4P5GFFQE", "reason": "customer callback for dispute C-100"}
```
200(`Cache-Control: no-store`):
```json
{"token": "98XX-CIRCLE07-SUB_I4LO4P5GFFQE", "kind": "msisdn", "value": "…"}
```
- 個別の権限 `unmask` と、理由(10〜500 文字)が要る。解除できる範囲は、請求を読める範囲と同じ:
  - 加入者のトークン: 請求を読める役割(`ra_analyst` `fraud_investigator` `care_agent`)だけ。`care_agent` は担当の circle だけ。
    `partner_agent` `retail_agent` は、`unmask` を持っていても解除できない(403)。
  - 加入者でないトークン(IMSI、端末、セルなど): インシデントを読める役割だけ。
- 成功も失敗も、毎回、監査記録に残る(`event: unmask`)。値は監査記録にも、ほかのどのストアにも残さない。
- 保管庫に無いトークンは 404。保管庫に届かない(止まっている、時間切れ、サービス用の資格情報が違う)ときは `503 vault_unavailable`。この試みも監査記録に残る(`outcome: error`)。

## 8. 監査、管理、運用

### `GET /audit?event=&actor=&outcome=&object_id=&trace_id=&before_seq=&limit=100`(`security_admin`)
```json
{"items": [{"seq": 41, "at": "…", "actor": "care07", "actor_roles": ["care_agent"], "event": "access_denied",
            "outcome": "denied", "object_type": "subscriber", "object_id": "…",
            "detail": {"permission": "subscriber.bill", "reason": "other_circle", "method": "GET",
                       "route": "/api/v1/subscribers/{sub_token}/bill"},
            "trace_id": "…", "row_hash": "…"}],
 "next_before_seq": null}
```
新しい順。続きは `before_seq=<next_before_seq>`。
`event`: `login` `access_denied` `unmask` `leakage_blocked` `injection_blocked` `incident_confirmed` `adjustment_proposed`
`approval_granted` `approval_rejected` `adjustment_batch_executed` `adjustment_executed` `adjustment_execution_failed`
`adjustment_retry_requested` `adjustment_reconciled` `reversal_requested` `reversal_approved` `reversal_rejected`
`adjustment_reversed` `role_granted` `role_revoked` `session_revoked` `logout` `audit_viewed` など。
- `adjustment_batch_executed`: 補償の1バッチ。OCS に送った結果の確定と同じトランザクションで書く
  (`detail`: `batch_no`、`items`、`done`、`failed`)。
- `audit_viewed`: この一覧、`/audit/verify`、`/ops/traces/{id}` を読んだこと(`detail` に絞り込みの条件と件数)。
- 認証前の失敗(ログインの失敗、壊れた・無いトークン)は、送り元と種類ごとに 60 秒の窓で最初の 5 件だけを1件ずつ書く。
  それを超えた分は数だけ数え、次の窓の最初の行の `detail.suppressed_before` に入れる。`detail.source` は送り元のアドレスの
  ハッシュの頭(アドレスそのものは書かない)。認証の済んだ利用者の拒否は、絞らずに1件ずつ書く。
  限界: 数えた分はプロセスの中にあり、API が落ちると端数は失われる。API を複数並べると、枠はプロセスごとになる。

### `GET /audit/verify?anchor_seq=&anchor_hash=`(契約への追加、`security_admin`)
ハッシュの鎖を先頭から計算し直す。
```json
{"ok": true, "rows": 1204, "broken_at_seq": null, "head_seq": 1204, "head_hash": "…", "anchor_ok": null}
```
- `head_seq` `head_hash`: いちばん新しい行の番号とハッシュ(鎖が切れているときは `null`)。
- `anchor_seq` と `anchor_hash`(両方、または両方なし)を渡すと、その行がいまも同じハッシュで残っているかを `anchor_ok` で返す。
- 表の外の控え: 監査記録を書くたび、`AUDIT_ANCHOR_EVERY`(既定 50)行ごとに、先頭の `seq` と `row_hash` をアプリのログ
  (logger `racopilot.audit.anchor`、`audit anchor seq=… row_hash=…`)に出す。このログを別のストアに集めておき、
  ときどき `anchor_seq` / `anchor_hash` に渡して確かめる。
- 歯止めと限界: `UPDATE` `DELETE` `TRUNCATE` はトリガーで止める。鎖は、途中の書き換えと削除を見つける。
  末尾の行をまとめて消されても鎖は通るが、控えの行まで消されていれば `anchor_ok: false` になる。
  最後の控えより新しい行だけを消された場合(最大 `AUDIT_ANCHOR_EVERY − 1` 行)は見つけられない。
  データベースの持ち主の権限でトリガーを外し、鎖を全部計算し直された場合も、控えと合わなくなる点でだけ分かる。

### 役割の管理(契約への追加、`security_admin`)
- `POST /admin/users/{user_id}/roles` 本文 `{"role": "approver_ops"}` → `{"user_id": "…", "role": "…", "granted": true}`
  自分自身には付けられない(403。監査記録の理由は `self_grant`)。別の `security_admin` が行う。
- `DELETE /admin/users/{user_id}/roles/{role}` → `{"user_id": "…", "role": "…", "revoked": true}`
- `POST /admin/users/{user_id}/revoke-sessions` → `{"user_id": "…", "revoked_sessions": 2}`

### `GET /ops/metrics?complaint_days=7`
`complaint_days`(1〜90)は苦情の量を数える日数。
```json
{"generated_at": "…",
 "pipeline": [{"component": "loader", "last_event_time": "…", "last_arrived_at": "…", "records": 1000, "errors": 2,
               "updated_at": "…", "lag_seconds": 90.0, "idle_seconds": 12.5, "error_rate": 0.002,
               "last_error_at": "…", "failing": false}],
 "api": {"window_minutes": 60, "requests": 120, "errors_5xx": 0, "denied": 4, "error_rate": 0.0,
         "p50_ms": 18.2, "p95_ms": 240.0},
 "llm": {"last_24h": {"calls": 10, "errors": 1, "error_rate": 0.1, "input_tokens": 52000, "output_tokens": 4100,
                      "cost_usd": 0.29, "p50_latency_ms": 2100.0, "p95_latency_ms": 6400.0},
         "all_time": {},
         "by_model": [{"model": "gpt-6.1-sol", "calls": 10, "input_tokens": 52000, "output_tokens": 4100,
                       "cost_usd": 0.29}],
         "copilot_turns_24h": 6, "degraded_turns_24h": 1},
 "revenue": {"revenue_at_risk": {"undercharged": 0.0, "overcharged": 260.0, "total": 260.0, "incidents": 1,
                                 "overcharged_outstanding": 160.0},
             "leakage_recovered": {"undercharge_stopped": 0.0, "incidents": 0, "credits_refunded": 650.0,
                                   "credited_subscribers": 13, "credits_paid": 750.0, "paid_items": 14},
             "incidents_open": 1, "incidents_by_status": {"open": 1},
             "time_to_detect_seconds": {"incidents": 1, "median": 600.0, "p95": 600.0},
             "alarm_to_incident_seconds": {"alarms": 1, "median": 2.1, "p95": 2.1, "max": 2.1}},
 "adjustments": {"by_status": {"reconciled": 1}},
 "security_24h": {"access_denied:denied": 4, "login": 12, "unmask": 1, "leakage_blocked:denied": 0},
 "complaints": {"days": 7, "from": "2026-12-06", "to": "2026-12-12", "total": 3, "previous_total": 1,
                "by_day": [{"day": "2026-12-06", "count": 0}],
                "by_circle": [{"circle": "CIRCLE07", "count": 2, "previous": 1}],
                "by_plan": [{"plan": "PP199", "count": 2, "previous": 1}, {"plan": null, "count": 1, "previous": 0}]}}
```
- `lag_seconds`: 出来事の時刻から、届くまで。`idle_seconds`: そのコンポーネントが最後に進んでから、いままで。
- `pipeline` の `component`: 取り込みは `loader:<topic>`(`records` は入れた記録、`errors` は読めずに飛ばした記録)、
  検知は `detector`(`records` は成功した「まとめる」の回数、`errors` は例外で落ちた回数)。`records` `errors` は数え始めからの累計。
- `last_error_at`: 最後にエラーを数えた時刻(無ければ `null`)。`failing`: 最後の更新でエラーを数えた
  (`last_error_at >= updated_at`)。検知なら、最後の「まとめる」が落ちたまま、まだ一度も成功していない。
  累計の `errors` は直った後も残るので、いま落ちているかは `failing` で見る。
- `revenue_at_risk` `incidents_open`: 開いている(`open` `confirmed`)インシデントだけ。`cleared` と `merged` は入らない。
  `revenue_at_risk` は、その取り漏れと取りすぎの合計。
- `revenue_at_risk.overcharged_outstanding`: 開いているインシデントの取りすぎのうち、まだ返していない額。インシデントごとに、
  そのインシデントの補償で実行の済んだ対象の額を差し引き、0 で止めて足す。`overcharged` は差し引かない総額。
- `leakage_recovered`: 手当ての済んだ(`mitigated` `closed`)インシデントの取り漏れと、突き合わせまで済んだ補償の額
  (`credits_refunded`、`credited_subscribers`)。`credits_paid` `paid_items` は、突き合わせの前でも実行の済んだ補償の対象の
  額と件数(止まった実行で済んだ分も入る)。
- `time_to_detect_seconds`: アラームの最初の出来事の時刻から、インシデントを開くまで。`cleared` と `merged` のインシデントは
  母集団に入れない。
- `alarm_to_incident_seconds`: アラームごとに、業務の DB に行ができてから(`alarm.created_at`)初めてインシデントに入るまで
  (`alarm.first_bundled_at`。V9 のトリガが付ける)。どちらも業務の DB の時計。要件「最初のアラームから 5 分以内」を測る。
  記録が届いてからアラームになるまでは `time_to_detect_seconds` の側。
  まとめ直しで付け替えた時刻は使わない(新しい ID のインシデントは前からのアラームを受け継ぐので、インシデントの作った時刻では
  測れない)。V10 より前からあるアラームは数えない。
- `complaints`: 取り込んだ苦情(`docintake` が入れた `document` の `complaint`)の量。苦情の受付と管理は既存の CRM の仕事で、
  ここは増え方を見るためだけに数える(苦情を管理する API は無い)。期間は `to`(いま = 届いている記録の最新の時刻と時計の
  遅いほうの日付)までの `days` 日で、日付は受付日。`previous_total` と各行の `previous` は、その前の同じ長さの期間。
  `by_day` は期間の全日(0 の日も入る)、`by_circle` `by_plan` は多い順で、どちらの期間にも 0 の行は入らない。
  サークル・プランの分からない苦情は `null` の行。受付日の無い苦情は数えない。
- `all_time` は `last_24h` と同じ形。`security_24h` のキーは `event`(許可)または `event:outcome`。

### `GET /ops/traces/{trace_id}`(契約への追加、`ra_analyst` / `security_admin`)
`trace_id` は 32 桁の16進(応答の `X-Trace-Id`、エラーの `trace_id`、監査記録の `trace_id`)。
```json
{"trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
 "spans": [{"span_id": "00f067aa0ba902b7", "parent": null, "name": "http.request",
            "started_at": "…", "ended_at": "…", "duration_ms": 412,
            "attrs": {"method": "POST", "route": "/api/v1/copilot/sessions/{session_id}/messages", "status": 200,
                      "duration_ms": 412}},
           {"span_id": "…", "parent": "00f067aa0ba902b7", "name": "copilot.turn", "started_at": "…", "ended_at": "…",
            "duration_ms": 398, "attrs": {}}],
 "audit": [{"seq": 41, "at": "…", "actor": "care07", "event": "access_denied", "outcome": "denied",
            "object_type": "subscriber", "object_id": "…"}],
 "llm_calls": [{"call_id": 7, "at": "…", "purpose": "copilot_chat", "model": "gpt-6.1-sol",
                "input_tokens": 5200, "output_tokens": 410, "cost_usd": 0.029, "latency_ms": 2100,
                "outcome": "end_turn"}]}
```
- `spans` は始まった順。`name`: `http.request`、`copilot.turn`、`copilot.tool`、`llm.call`、executor の処理など。
  `parent` は親の `span_id`(リクエストの `traceparent` から来た親は、この一覧に無いことがある)。
- `attrs` に入るのは、経路のひな型・状態・時間・件数など。リクエストの本文や平文の値は入らない。
- `audit` は、監査記録を読める人(`security_admin`)にだけ返す。`ra_analyst` には `null`
  (trace id は呼ぶ側が `traceparent` で決められるので、足跡の API から他人の監査記録を引けないようにする)。
- 読んだことは監査記録に残る(`audit_viewed`、`object_type: trace`)。
- その trace id の記録が何も無ければ 404。

## 9. 環境変数

`racopilot.config.Settings` の項目(`PG_DSN`、`VAULT_PG_DSN`、`ANALYTICS_URL`、`QDRANT_URL`、`JWT_KEY_FILE`、`MASK_KEY_FILE`、
`VAULT_KEY_FILE`、`VAULT_URL`、`VAULT_SERVICE_TOKEN_FILE`、`OPENAI_API_KEY`、`KEY_VAULT_URL`、`OCS_URL`)のほかに、次を読む。

| 変数 | 既定 | 意味 |
|---|---|---|
| `API_HOST` `API_PORT` | `127.0.0.1` `8080` | 待ち受け |
| `API_PG_POOL` | `16` | PostgreSQL の接続の上限 |
| `CONSOLE_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | CORS で許す origin |
| `INQUIRY_AGENT_MODEL` `RA_AGENT_MODEL` | `gpt-6-luna` `gpt-6.1-sol` | copilot のエージェントのモデル。加入者の案件は請求の問い合わせの担当、インシデントは収益保証の担当(ADR 0013)。請求の問い合わせの答えが引用の確かめに落ちたら `RA_AGENT_MODEL` で答え直す。苦情の判定(`disputes`)も `INQUIRY_AGENT_MODEL` |
| `COPILOT_EFFORT` `COPILOT_TIMEOUT_S` | `low` `30` | copilot の LLM(OpenAI の Responses API)の考える深さと、1回の呼び出しの時間切れ |
| `VAULT_URL` `VAULT_SERVICE_TOKEN_FILE` | なし | 保管庫のサービス(`python -m racopilot.vault`)の URL と、サービス用の資格情報のファイル。API は保管庫をこのサービス経由でしか使わない(`VAULT_URL` が無ければ保管庫なしで、`/unmask` は 503)。是正の実行は API の中では動かさず、承認の通知を受けた `python -m racopilot.executor` がする |
| `VAULT_HOST` `VAULT_PORT` | `127.0.0.1` `8091` | 保管庫のサービスの待ち受け(コンテナでは `VAULT_HOST=0.0.0.0`) |
| `AUDIT_ANCHOR_EVERY` | `50` | 監査記録の何行ごとに、先頭の `seq` とハッシュをログ(`racopilot.audit.anchor`)に出すか |
| `DEMO_USERS_FILE` | `.secrets/demo-users.json` | `python -m racopilot.auth.seed` がデモ用の利用者のパスワードを書く先(コミットしない、表示しない) |

`OPENAI_API_KEY` が無く、`KEY_VAULT_URL` の Key Vault からも読めないとき、copilot は縮退モードで動く(ほかの API は変わらない)。
