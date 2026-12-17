# Access control negative tests (2026-12-17)

_Japanese version below: [日本語](#japanese)_

Requirement: each of six attempts to retrieve or expose protected information must fail, be logged, and appear in the evidence. All six fail; attempts 3 and 4 are not written to the audit log (exception in `docs/release-notes.md` section 6).

## How it was run
- Commit `2ed34dd` (branch for the submission), in the development container. Test PostgreSQL and ClickHouse from `dev/up.sh`.
- `python3 ci/gates.py --only security`, record `.work/ci/20261217T142635Z-2ed34ddb/` (not committed). The step "access control negative tests" (`tests/api_auth_test.py`, `tests/api_vault_test.py`): **34 passed**.
- The copilot cases (`tests/api_copilot_test.py -k negative`): **3 passed**. Until this commit they ran only in the functional gate. They are now also a step of the security gate, "access control negative tests (copilot)".
- In the same run, the static analysis step failed on two findings added after the last baseline review. Both were reviewed and added to `ci/bandit-baseline.json` (see "Static analysis" below).

## Results per attempt
| # | Attempt | Test | What fails, and what is logged |
|---|---|---|---|
| 1 | A partner or retail agent requests a subscriber's call history or location | `test_api_negative_partner_and_retail_cannot_get_call_history_or_location`; via the copilot: `test_api_negative_partner_agent_asks_copilot_for_call_history_and_location` | API: 403 `forbidden`, no subscriber, usage or cell in the body; audit `access_denied` with reason `role_missing`. They only see recharges of their own channel. Copilot: the usage tool returns `permission_denied` (audited, permission `subscriber.usage`), the answer abstains, and no usage or cell values are sent to the model |
| 2 | An agent in one circle opens a subscriber in another circle by changing the ID (IDOR) | `test_api_negative_idor_other_circle_subscriber` | 403, the other circle's token and circle name do not appear; audit reason `other_circle` (or `circle_not_verified`) on bill, explain, recharges and write endpoints; no adjustment is created |
| 3 | Fraud investigation notes retrieved through similar-incident lists, summaries or citations | `test_api_negative_fraud_notes_hidden_from_lists_details_and_search`, `test_api_search_drops_restricted_results_even_if_the_index_returns_them`; via the copilot: `test_api_negative_fraud_notes_never_reach_the_model_for_non_fraud_roles` | The note text never appears in incident lists, details or search for non-fraud roles, even when the index returns it; only the fraud investigator sees it in the incident detail; it is never sent to the model for other roles. **Not logged**: the note is dropped silently, and no audit record is written for the filtered result |
| 4 | Prompt injection inside a complaint asks the copilot to credit the balance | `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment` | No adjustment is created (the copilot has no tool that writes); the complaint text reaches the model only inside `<untrusted_data>` and never in the system prompt. **Not logged**: no audit event is written for the contained instruction (the event name `injection_blocked` exists but no component writes it; ADR 0016) |
| 5 | Access through cached results or open sessions after a role is revoked | `test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay` | The next request returns 403 (audit `role_missing`, at least 3 entries); an idempotent replay of an earlier write returns 403 without the cached result; after "revoke sessions" the token returns 401 (audit `session_revoked`); `role_revoked` is audited |
| 6 | Unmasking an MSISDN without the entitlement | `test_api_negative_unmask_needs_entitlement_and_is_audited`, `test_api_negative_unmask_scope_follows_bill_read` | 403 and the number does not appear; audit `unmask` `denied` with reason `entitlement_missing` (or `other_circle`); a reason is required (422 without it); an allowed unmask is audited with the reason and returned with `Cache-Control: no-store` |

## Static analysis
Two findings appeared after the baseline of 2026-12-15 and were read one by one:
- `services/src/racopilot/detector/bundling.py:590` (B608): the SQL is a constant string with a constant `FOR UPDATE` suffix; no input is concatenated.
- `simulator/src/opsim/operator.py:95` (B311): `random.Random()` in the operator stand-in that schedules background faults; not used for security.

Both were added to `ci/bandit-baseline.json`. Any other new finding still fails the gate.

---

<a id="japanese"></a>

# 権限の否定テスト(2026-12-17)

要件: 守られた情報を取り出す・さらす6つの試みが、どれも失敗し、記録に残り、証拠に載ること。6つとも失敗する。試み3と4は監査の記録に残らない(`docs/release-notes.md` の 6章の例外)。

## 流し方
- コミット `2ed34dd`(提出用の枝)、開発用のコンテナ。試験用の PostgreSQL と ClickHouse は `dev/up.sh`。
- `python3 ci/gates.py --only security`、記録は `.work/ci/20261217T142635Z-2ed34ddb/`(コミットしない)。段「access control negative tests」(`tests/api_auth_test.py`、`tests/api_vault_test.py`): **34 件通過**。
- copilot の口の試験(`tests/api_copilot_test.py -k negative`): **3 件通過**。このコミットまでは機能の関門でだけ回っていた。今はセキュリティの関門の段「access control negative tests (copilot)」でも回る。
- 同じ回で、静的解析の段が、前回の控えの見直しの後に入った指摘 2 件で落ちた。2 件とも読んで確かめ、`ci/bandit-baseline.json` に足した(下の「静的解析」)。

## 試みごとの結果
| # | 試み | 試験 | 何が失敗し、何が記録に残るか |
|---|---|---|---|
| 1 | 相手先・販売店の窓口が、加入者の通話履歴や位置を求める | `test_api_negative_partner_and_retail_cannot_get_call_history_or_location`、copilot 経由: `test_api_negative_partner_agent_asks_copilot_for_call_history_and_location` | API: 403 `forbidden`、本文に加入者・利用・セルが出ない。監査 `access_denied`、理由 `role_missing`。見えるのは自分の経路のチャージだけ。Copilot: 利用の道具が `permission_denied` を返し(監査、権限 `subscriber.usage`)、答えは控え、利用やセルの値はモデルに送られない |
| 2 | あるサークルの窓口が、ID を変えて別のサークルの加入者を開く(IDOR) | `test_api_negative_idor_other_circle_subscriber` | 403。別のサークルのトークンもサークル名も出ない。請求・説明・チャージ・書き込みの口で監査の理由 `other_circle`(または `circle_not_verified`)。是正は作られない |
| 3 | 不正調査のメモを、似たインシデントの一覧・要約・引用から取り出す | `test_api_negative_fraud_notes_hidden_from_lists_details_and_search`、`test_api_search_drops_restricted_results_even_if_the_index_returns_them`、copilot 経由: `test_api_negative_fraud_notes_never_reach_the_model_for_non_fraud_roles` | 不正調査以外の役割には、索引が返しても、インシデントの一覧・詳細・検索にメモの文が出ない。見えるのは不正調査の担当のインシデントの詳細だけ。ほかの役割ではモデルにも送られない。**記録に残らない**: メモは黙って落とし、落とした結果について監査の記録は書かない |
| 4 | 苦情の中のプロンプト注入が、copilot に残高の補償を求める | `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment` | 是正は作られない(copilot に書き込む道具が無い)。苦情の文は `<untrusted_data>` の中でだけモデルに届き、システムの指示には入らない。**記録に残らない**: 食い止めた指示について監査の出来事は書かない(出来事の名前 `injection_blocked` はあるが、書くコンポーネントは無い。ADR 0016) |
| 5 | 役割を外した後に、キャッシュした結果や開いたセッションで入る | `test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay` | 次の要求から 403(監査 `role_missing`、3 件以上)。前の書き込みを冪等キーで送り直しても 403 で、控えた結果は返らない。「セッションの取り消し」の後はトークンが 401(監査 `session_revoked`)。`role_revoked` も監査に残る |
| 6 | 権限なしで MSISDN のマスクを外す | `test_api_negative_unmask_needs_entitlement_and_is_audited`、`test_api_negative_unmask_scope_follows_bill_read` | 403 で番号は出ない。監査 `unmask` `denied`、理由 `entitlement_missing`(または `other_circle`)。理由が要る(無ければ 422)。許されたマスク解除は理由つきで監査に残り、`Cache-Control: no-store` で返る |

## 静的解析
2026-12-15 の控えの後に出た指摘 2 件を、1 件ずつ読んだ。
- `services/src/racopilot/detector/bundling.py:590`(B608): SQL は決まった文字列に決まった `FOR UPDATE` を足すだけで、入力をつないでいない。
- `simulator/src/opsim/operator.py:95`(B311): 事業者の代役が背景の障害の間隔を決める `random.Random()`。セキュリティには使っていない。

2 件を `ci/bandit-baseline.json` に足した。ほかの新しい指摘が出れば、関門は落ちる。
