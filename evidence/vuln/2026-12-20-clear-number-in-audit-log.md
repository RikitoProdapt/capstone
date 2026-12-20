# Clear phone numbers typed by users reached the audit log (2026-12-20)

_Japanese version below: [日本語](#japanese)_

This is a rehearsal of `docs/vulnerability-response.md` on a real finding in our own code. The panel's seed pack has not been received, so this is not the seeded vulnerability.

- **Source:** `develop` at `afcd92b` (the submitted state on 2026-12-18).
- **Found:** 2026-12-20, by an internal security audit (several independent reviewers; two found it separately and reproduced it).
- **Fixed:** commits `94963a4`, `d752e73`, `394f5c7`, `37b8436`, `6adfab6`, `92fb1d2`, `f0a10b0` (each later commit closes forms an independent check still got through).
- **Confirmed:** independent re-checks after each commit; final result below.

## What happens
Any caller can put a clear phone number into the audit log, which security admins read on the Audit screen:

| Request (before the fix) | Response | Audit row |
|---|---|---|
| `POST /api/v1/unmask {"token":"9820012345","reason":"..."}` as a partner agent | 403 | `unmask` `denied`, `object_id` = `9820012345` |
| `GET /api/v1/incidents/9820012345` | 403 | `access_denied`, `object_id` = `9820012345` |
| `POST /api/v1/auth/login {"user_id":"9820012345", ...}` (no account needed) | 401 | `login` `denied`, `actor` = `9820012345` |

The same happened in free text that people type (confirmed cause, reasons, comments): forms such as `98 76 50 12 34` or `x_9820012345` passed the outbound check. The cause also went on to the search index, the complaint links and the CRM outbox.

## Severity and impact
- **High.** The brief caps criterion 3 at 2 when clear sensitive data is found in a log during review. The audit log is append-only, so a row cannot be removed without re-issuing the hash chain.
- **Data reached:** only values that a caller typed. No subscriber data from the stores leaked this way.
- **Who can exploit it:** anyone who can reach the API; the login path needs no account.

## Root cause
`audit.write` passed only `detail` through the outbound check. `actor` and `object_id` were assumed to be IDs, but the input shapes (`USER_PATTERN`, `TOKEN_PATTERN`, `ID_PATTERN`) accept digits. The outbound check finds numbers in prose; it is not a test for "this value is an ID". The same assumption was searched for elsewhere. It was also found in the confirmed cause, adjustment reasons and comments, notes, the dispute-triage reason and incoming `traceparent` headers, and all of these are fixed in the same series.

## Fix
- `services/src/racopilot/audit.py`: `actor` and `object_id` keep their value only if it is one of this system's ID shapes. Any other value with 10 or more digits is replaced whole with `[REMOVED]`, whatever the separators. Values are redacted before hashing, so the chain stays valid.
- `services/src/racopilot/copilot/guard.py` `redact_typed`: before storage, text that people type loses every run of 10 or more digits joined by spaces or punctuation. Valid dates and times are kept. The same rule applies to free-text fields in audit `detail`.
- `services/src/racopilot/tracing.py`: a `traceparent` trace ID with 10 or more digits in a row is replaced.

## Regression test and independent check
- Test: `services/tests/api_auth_test.py::test_api_negative_clear_number_typed_by_a_user_is_denied_and_not_stored_in_clear`. It is in the security gate (`access control negative tests`).
  - It fails on `afcd92b`: `object_id` is `9820012345`.
  - It fails on `fa348a4` (after the first fix): 5 variants still leak.
  - It passes on the final commit.
- Independent check: a separate reviewer, who did not write the fix, re-ran its own probe after each commit. The probe sent each value from three roles to `/unmask`, to `/incidents/{id}` and as a login ID, then searched every column of `audit_log` and `trace_span`. Results per round:

| Commit | Plain and hyphenated numbers | Dot, underscore, colon, letters attached | Numbers inside ID shapes | Free text in `detail` |
|---|---|---|---|---|
| `afcd92b` | leak | leak | leak | leak |
| `94963a4` | blocked | leak | leak | leak |
| `d752e73` | blocked | blocked | leak | leak |
| `394f5c7` | blocked | blocked | 2 forms leak | leak |
| `37b8436` | blocked | blocked | 1 form leaks | 4 forms leak |
| `6adfab6` | blocked | blocked | blocked | ; and dash separators, zero-width characters, spaced Indian digits leak |
| `92fb1d2` | blocked | blocked | blocked | ` - ` and Excel thousands separators leak |
| `f0a10b0` (final) | blocked | blocked | blocked | blocked (77 + 45 probe cases; only the accepted residuals below remain) |

- Hash-chain check (`verify_chain`): ok in every round.
- Normal IDs stayed unchanged in every round: `INC-20261217-ABCD1234`, UUIDs, subscriber tokens and user IDs.

**Accepted residual.** These forms are deliberate encodings and are kept as written: a number placed inside a UUID-shaped value (a real ID's last group often holds 10 or more digits, so UUIDs are kept as they are), letters between digit groups, separators of 3 or more characters, ` / ` between digit groups (kept so that lists of amounts stay readable), a number disguised as a time or an incident date, and a number sent in pieces over several requests. Ordinary text has a few false positives, which are removed: rows pasted from a table, compact date-time stamps and long numbered references.

**Gate.** The regression test is in the security gate. The final security gate passed locally at `f0a10b0`.

**Clean-up (step 7).** The VM was not checked. It is deallocated, and its `audit_log` may hold rows written before the fix. Clearing them means re-issuing the hash chain, which is an operator decision.

---

<a id="japanese"></a>

# 利用者が打った平文の電話番号が監査記録に入っていた(2026-12-20)

`docs/vulnerability-response.md` の手順を、自分たちのコードで見つかった実際の穴で予行したもの。審査側の種の一式は受け取っていないので、仕込まれた脆弱性そのものではない。

- **元:** `develop` の `afcd92b`(2026-12-18 に提出した状態)
- **見つけた日:** 2026-12-20。中の監査(独立した複数の調べ役。2人が別々に見つけて再現した)
- **直した:** `94963a4`、`d752e73`、`394f5c7`、`37b8436`、`6adfab6`、`92fb1d2`、`f0a10b0`(後のものほど、独立の確認でまだ抜けた形を塞ぐ)
- **確かめた:** コミットごとに独立の確認をやり直した。最後の結果は下

## 何が起きるか
誰でも、平文の電話番号を監査記録に書き込めた。監査記録は、セキュリティ管理が Audit の画面で読む。

| 要求(直す前) | 応答 | 監査記録の行 |
|---|---|---|
| 相手先の窓口として `POST /api/v1/unmask {"token":"9820012345","reason":"..."}` | 403 | `unmask` `denied`、`object_id` が `9820012345` |
| `GET /api/v1/incidents/9820012345` | 403 | `access_denied`、`object_id` が `9820012345` |
| `POST /api/v1/auth/login {"user_id":"9820012345", ...}`(アカウントは要らない) | 401 | `login` `denied`、`actor` が `9820012345` |

人が打つ文(確定する原因、理由、コメント)でも同じことが起きていた。`98 76 50 12 34` や `x_9820012345` のような形は、外に出す文の検査を通った。原因の文は、そのあと検索の索引、苦情との結び付け、CRM への連絡にも入った。

## 深刻度と影響
- **高。** 課題文は、審査で平文の機微なデータがログに見つかれば、基準3を2点で止める。監査記録は追記しかできないので、行を消すにはハッシュの鎖を作り直す必要がある。
- **届いたデータ:** 呼んだ人が打った値だけ。ストアにある加入者のデータが、この道で漏れたことはない。
- **悪用できる人:** API に届く人なら誰でも。ログインの道はアカウントも要らない。

## 原因
`audit.write` は `detail` しか外に出す文の検査に通していなかった。`actor` と `object_id` は ID だと決めてかかっていたが、入力の形(`USER_PATTERN`、`TOKEN_PATTERN`、`ID_PATTERN`)は数字を通す。外に出す文の検査は、文の中から番号を探すもので、「この値は ID か」を見分けるものではない。同じ思い込みをほかの場所でも探した。確定する原因、是正の理由とコメント、メモ、苦情の判定の理由、受け取る `traceparent` でも見つかり、同じ一連のコミットで直した。

## 直したこと
- `services/src/racopilot/audit.py`: `actor` と `object_id` は、このシステムの ID の形のときだけ値をそのまま残す。それ以外で数字が合わせて10個以上ある値は、区切りを問わず値ごと `[REMOVED]` にする。伏せるのはハッシュを計算する前なので、鎖は保たれる。
- `services/src/racopilot/copilot/guard.py` の `redact_typed`: 人が打つ文は、保存する前に、空白や記号でつないで数字が10個以上になる並びを消す。正しい日付と時刻は残す。監査の `detail` の文の項目にも同じ規則をかける。
- `services/src/racopilot/tracing.py`: `traceparent` の trace ID に数字が10桁以上続いていれば、作り直す。

## 回帰テストと独立の確認
- 試験: `services/tests/api_auth_test.py::test_api_negative_clear_number_typed_by_a_user_is_denied_and_not_stored_in_clear`。security の関門(`access control negative tests`)に入っている。
  - `afcd92b` で失敗する。`object_id` が `9820012345` になる。
  - `fa348a4`(最初の直しの後)でも失敗する。5つの形がまだ漏れる。
  - 最後のコミットで通る。
- 独立の確認: 直しを書いていない別の確認役が、コミットのたびに自分の probe を回し直した。probe は、3つの役割からそれぞれの値を `/unmask` と `/incidents/{id}` に送り、ログインの ID にも使い、そのあと `audit_log` と `trace_span` の全部の列を探した。回ごとの結果は上の英語の表のとおり。
- ハッシュの鎖の検査(`verify_chain`): どの回でも ok。
- ふつうの ID はどの回でもそのまま残った: `INC-20261217-ABCD1234`、UUID、加入者のトークン、利用者 ID。

**許した残り。** 次の形は、わざと崩して書いたものとして、書かれたまま残る: UUID の形の中に入れた番号(本物の ID の最後の組にも10桁以上の数字がよく続くので、UUID はそのまま残す)、数字の組の間に英字を挟んだもの、3文字以上の区切り、数字の組の間の ` / `(金額を並べた文を読めるままにするため)、時刻やインシデントの日付に見せた番号、何回かの要求に分けて送った番号。ふつうの文の誤検知もいくつかあり、消える: 表から貼った行、区切りの無い日時、長い通し番号の付いた参照。

**関門。** 回帰テストは security の関門に入っている。最後の security の関門は、手元の `f0a10b0` で通った。

**後始末(手順7)。** VM は確かめていない。割り当てを外してあり、その `audit_log` には直す前に書かれた行があるかもしれない。消すにはハッシュの鎖を作り直す必要があり、事業者が決めること。
