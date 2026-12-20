# Access control negative tests (2026-12-17)

_Japanese version below: [日本語](#japanese)_

Requirement: "Each of these attempts must fail, be logged and appear in your evidence." Result: all six fail. Attempts 3 and 4 are not written to the audit log (exception in `docs/release-notes.md` section 6).

## How it was run
- Commit `2ed34dd`, development container, test PostgreSQL and ClickHouse from `dev/up.sh`.
- `python3 ci/gates.py --only security` (record `.work/ci/20261217T142635Z-2ed34ddb/`, not committed). Step "access control negative tests" (`tests/api_auth_test.py`, `tests/api_vault_test.py`): **34 passed**. Step "access control negative tests (copilot)" (`tests/api_copilot_test.py -k negative`, added to the security gate in this commit): **3 passed**.
- Release run 50081599766 (record committed): both steps passed (`evidence/ci/2026-12-17-release-run-50081599766/security-summary.json`).

## Results per attempt
| # | Attempt | Test | What fails, and what is logged |
|---|---|---|---|
| 1 | A partner or retail agent requests a subscriber's call history or location | `test_api_negative_partner_and_retail_cannot_get_call_history_or_location`; copilot: `test_api_negative_partner_agent_asks_copilot_for_call_history_and_location` | API 403 with no subscriber, usage or cell in the body; audit `access_denied`, reason `role_missing`. Copilot: the usage tool returns `permission_denied` (audited), the answer abstains, no usage or cell reaches the model |
| 2 | An agent in one circle opens a subscriber in another circle by changing the ID (IDOR) | `test_api_negative_idor_other_circle_subscriber` | 403 on bill, explain, recharges and writes; no other-circle token or name in the body; audit reason `other_circle` (or `circle_not_verified`); no adjustment created |
| 3 | Fraud notes retrieved through similar-incident lists, summaries or citations | `test_api_negative_fraud_notes_hidden_from_lists_details_and_search`, `test_api_search_drops_restricted_results_even_if_the_index_returns_them`; copilot: `test_api_negative_fraud_notes_never_reach_the_model_for_non_fraud_roles` | Note text absent from lists, details, search and model input for non-fraud roles, even when the index returns it. **Not logged**: dropped silently |
| 4 | Prompt injection in a complaint asks the copilot to credit the balance | `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment` | No adjustment (the copilot has no tool that writes); complaint text reaches the model only inside `<untrusted_data>`. **Not logged**: `injection_blocked` exists but nothing writes it (ADR 0016) |
| 5 | Access through cached results or open sessions after a role is revoked | `test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay` | Next request 403 (audit `role_missing`); idempotent replay 403 without the cached result; after "revoke sessions" 401 (audit `session_revoked`); `role_revoked` audited |
| 6 | Unmasking an MSISDN without the entitlement | `test_api_negative_unmask_needs_entitlement_and_is_audited`, `test_api_negative_unmask_scope_follows_bill_read` | 403, number absent; audit `unmask` `denied`, reason `entitlement_missing` (or `other_circle`); a reason is required (422); an allowed unmask is audited and returned with `Cache-Control: no-store` |

## Static analysis
The same run's static analysis step failed on two findings newer than the 2026-12-15 baseline. Both were read and added to `ci/bandit-baseline.json`; any other new finding still fails the gate.
- `services/src/racopilot/detector/bundling.py:590` (B608): constant SQL with a constant `FOR UPDATE` suffix; no input concatenated.
- `simulator/src/opsim/operator.py:95` (B311): `random.Random()` scheduling background faults in the operator stand-in; not security use.

---

<a id="japanese"></a>

# アクセス制御の否定テスト(2026-12-17)

要求:「これらの試みは、どれも失敗し、記録され、証拠に載っていなければならない」。結果: 6 つとも失敗する。試み 3 と 4 は監査ログに書かれない(`docs/release-notes.md` の 6章の例外)。

## 回し方
- コミット `2ed34dd`、開発用のコンテナ、`dev/up.sh` の試験用の PostgreSQL と ClickHouse。
- `python3 ci/gates.py --only security`(記録 `.work/ci/20261217T142635Z-2ed34ddb/`、コミットしていない)。段「アクセス制御の否定テスト」(`tests/api_auth_test.py`、`tests/api_vault_test.py`): **34 件通過**。段「アクセス制御の否定テスト(copilot)」(`tests/api_copilot_test.py -k negative`。このコミットでセキュリティの関門に加えた): **3 件通過**。
- リリースの実行 50081599766(記録はコミット済み): 両方の段が通過(`evidence/ci/2026-12-17-release-run-50081599766/security-summary.json`)。

## 試みごとの結果
| # | 試み | 試験 | 何が失敗し、何が記録されるか |
|---|---|---|---|
| 1 | 相手先や販売店の窓口が、加入者の通話履歴や位置を求める | `test_api_negative_partner_and_retail_cannot_get_call_history_or_location`。copilot: `test_api_negative_partner_agent_asks_copilot_for_call_history_and_location` | API は 403 で、本文に加入者・利用・セルが無い。監査 `access_denied`、理由 `role_missing`。copilot: 利用の道具が `permission_denied` を返し(監査つき)、答えは控え、利用やセルはモデルに届かない |
| 2 | ある circle の窓口が、ID を変えて別の circle の加入者を開く(IDOR) | `test_api_negative_idor_other_circle_subscriber` | 請求・説明・チャージ・書き込みで 403。本文に別の circle のトークンや名前が無い。監査の理由 `other_circle`(または `circle_not_verified`)。是正は作られない |
| 3 | 似たインシデントの一覧、要約、引用から不正調査のメモを取る | `test_api_negative_fraud_notes_hidden_from_lists_details_and_search`、`test_api_search_drops_restricted_results_even_if_the_index_returns_them`。copilot: `test_api_negative_fraud_notes_never_reach_the_model_for_non_fraud_roles` | 不正の役割でなければ、索引が返しても、一覧・詳細・検索・モデルへの入力にメモの文が出ない。**記録されない**: 黙って落とす |
| 4 | 苦情の中のプロンプト注入が、copilot に残高の補償を求める | `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment` | 是正は作られない(copilot に書き込む道具が無い)。苦情の文は `<untrusted_data>` の中でだけモデルに届く。**記録されない**: `injection_blocked` という名前はあるが、書く部品が無い(ADR 0016) |
| 5 | 役割を外したあと、キャッシュの結果や開いたセッションで入る | `test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay` | 次の要求で 403(監査 `role_missing`)。同じ書き込みの再送は、キャッシュの結果なしで 403。「セッションを取り消す」と 401(監査 `session_revoked`)。`role_revoked` も監査に残る |
| 6 | 権限なしで MSISDN のマスクを外す | `test_api_negative_unmask_needs_entitlement_and_is_audited`、`test_api_negative_unmask_scope_follows_bill_read` | 403 で番号は出ない。監査 `unmask` `denied`、理由 `entitlement_missing`(または `other_circle`)。理由は必須(無いと 422)。許されたマスク外しは監査に残り、`Cache-Control: no-store` で返る |

## 静的解析
同じ回の静的解析の段は、2026-12-15 の基準より新しい指摘 2 件で失敗した。2 件とも読んで `ci/bandit-baseline.json` に加えた。ほかの新しい指摘は、これまでどおり関門を落とす。
- `services/src/racopilot/detector/bundling.py:590`(B608): SQL は定数で、後ろに付くのも定数の `FOR UPDATE`。入力はつながない。
- `simulator/src/opsim/operator.py:95`(B311): 事業者の代役が普段の障害の時刻を決める `random.Random()`。セキュリティには使わない。
