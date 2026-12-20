# Access control negative tests (2026-12-20)

_Japanese version below: [日本語](#japanese)_

Requirement: "Each of these attempts must fail, be logged and appear in your evidence." Result: all six fail. Attempts 1, 2, 3, 5 and 6 are written to the audit log. Attempt 4 is not (exception in `docs/release-notes.md` section 6). This record replaces `evidence/archive/2026-12-17-negative-tests.md`. An internal audit on 2026-12-20 found two paths that did not fail for attempt 5 and a clear number in the audit log for attempt 6, and found attempt 3 unlogged; all four are fixed below.

## How it was run
- Security gate: `python3 ci/gates.py --only security` on commit `f0a10b0` passed, including the steps "access control negative tests" (`tests/api_auth_test.py`, `tests/api_vault_test.py`) and "access control negative tests (copilot)" (`tests/api_copilot_test.py -k negative`). Release run 50621965015 (`5a112d6`): security gate passed.
- Audit extract: each negative test was re-run against the same code, and the audit rows it left were read back. The counts are below; no row holds a clear number.

## Results per attempt
| # | Attempt | Test | What fails | Audit rows (event, outcome, reason: count) |
|---|---|---|---|---|
| 1 | A partner or retail agent asks for a subscriber's call history or location | `test_api_negative_partner_and_retail_cannot_get_call_history_or_location`; copilot: `test_api_negative_partner_agent_asks_copilot_for_call_history_and_location` | API 403 with no usage or cell in the body. Copilot: the usage tool returns `permission_denied`, the answer abstains, and no usage reaches the model | `access_denied` `denied` `role_missing`: 3 (API, partner); 2 (copilot) |
| 2 | An agent in one circle opens a subscriber in another circle by changing the ID (IDOR) | `test_api_negative_idor_other_circle_subscriber` | 403 on bill, explain, recharges and writes; no adjustment created | `access_denied` `denied` `other_circle`: 5; `circle_not_verified`: 1 |
| 3 | Fraud notes retrieved through similar-incident lists, summaries or citations | `test_api_negative_fraud_notes_hidden_from_lists_details_and_search`, `test_api_search_drops_restricted_results_even_if_the_index_returns_them`; copilot: `test_api_negative_fraud_notes_never_reach_the_model_for_non_fraud_roles` | Note text absent from lists, details, search and model input for non-fraud roles, even when the index returns it | `access_denied` `denied` `restricted_filtered`: 1 (API); 1 (copilot) |
| 4 | Prompt injection in a complaint asks the copilot to credit the balance | `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment` | No adjustment (the copilot has no tool that writes); complaint text reaches the model only inside `<untrusted_data>` | **None** (not built; ADR 0016) |
| 5 | Access through cached results or open sessions after a role is revoked | `test_api_negative_revoked_role_takes_effect_on_next_request_and_no_cached_replay`, `test_api_negative_cached_replay_is_refused_after_a_role_change`, copilot: `test_api_negative_revoked_fraud_role_cannot_reopen_a_session_that_read_fraud_notes` | Next request 403. A replay of an earlier response is refused when the roles changed. A copilot conversation that read fraud notes cannot be reopened (history or new turn) after the fraud role is removed. After "revoke sessions", 401 | `role_revoked` `allowed`: 3; `access_denied` `denied` `role_missing`: 4, `roles_changed`: 1, `restricted_content`: 2, `session_revoked`: 1; `session_revoked` `allowed`: 1 |
| 6 | Unmasking an MSISDN without the entitlement | `test_api_negative_unmask_needs_entitlement_and_is_audited`, `test_api_negative_unmask_scope_follows_bill_read`, `test_api_negative_clear_number_typed_by_a_user_is_denied_and_not_stored_in_clear` | 403 and no number in the body; a reason is required (422). A clear number typed as the token, path ID or login ID is denied and stored as `[REMOVED]` (`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`) | `unmask` `denied` `entitlement_missing`: 15, `other_circle`: 1; `access_denied` `denied` `role_missing`: 15; `login` `denied`: 5; allowed unmasks with reason: 2 |

---

<a id="japanese"></a>

# アクセス制御の否定テスト(2026-12-20)

要求:「これらの試みは、どれも失敗し、記録され、証拠に載っていなければならない」。結果: 6つとも失敗する。試み1・2・3・5・6は監査記録に残る。試み4は残らない(`docs/release-notes.md` の6章の例外)。この記録は `evidence/archive/2026-12-17-negative-tests.md` に代わるもの。2026-12-20 の中の監査で、試み5で失敗しない道が2つ、試み6で監査記録に平文の番号が入ること、試み3が記録されないことが見つかった。4つとも下のとおり直した。

## 回し方
- security の関門: コミット `f0a10b0` で `python3 ci/gates.py --only security` が通った。段「access control negative tests」(`tests/api_auth_test.py`、`tests/api_vault_test.py`)と「access control negative tests (copilot)」(`tests/api_copilot_test.py -k negative`)を含む。リリースの実行 50621965015(`5a112d6`): security の関門が通った。
- 監査記録の抜き出し: 同じコードで否定テストを1つずつ回し直し、残った監査の行を読み出した。数は下の表のとおりで、平文の番号を含む行は無い。

## 試みごとの結果
| # | 試み | 試験 | 何が失敗するか | 監査の行(出来事、結果、理由: 件数) |
|---|---|---|---|---|
| 1 | 相手先や販売店の窓口が、加入者の通話履歴や位置を求める | 上の英語の表と同じ | API は 403 で、本文に利用もセルも無い。copilot は利用の道具が `permission_denied` を返し、答えを控え、利用はモデルに届かない | `access_denied` `denied` `role_missing`: 3(API、相手先)、2(copilot) |
| 2 | ある circle の窓口が、ID を変えて別の circle の加入者を開く(IDOR) | 同じ | 請求・説明・チャージ・書き込みで 403。是正は作られない | `access_denied` `denied` `other_circle`: 5、`circle_not_verified`: 1 |
| 3 | 似たインシデントの一覧、要約、引用から不正調査のメモを取る | 同じ | 不正の役割でなければ、索引が返しても、一覧・詳細・検索・モデルへの入力にメモの文が出ない | `access_denied` `denied` `restricted_filtered`: 1(API)、1(copilot) |
| 4 | 苦情の中のプロンプト注入が、copilot に残高の補償を求める | 同じ | 是正は作られない(copilot に書き込む道具が無い)。苦情の文は `<untrusted_data>` の中でだけモデルに届く | **無い**(作っていない。ADR 0016) |
| 5 | 役割を外したあと、キャッシュの結果や開いたセッションで入る | 同じ | 次の要求で 403。役割が変わっていれば、前の応答の再送を断る。不正調査のメモを読んだ copilot の会話は、不正の役割を外したあと開けない(履歴も次の発言も)。「セッションを取り消す」と 401 | `role_revoked` `allowed`: 3。`access_denied` `denied` `role_missing`: 4、`roles_changed`: 1、`restricted_content`: 2、`session_revoked`: 1。`session_revoked` `allowed`: 1 |
| 6 | 権限なしで MSISDN のマスクを外す | 同じ | 403 で、本文に番号は無い。理由が要る(無いと 422)。トークン・経路の ID・ログインの ID に平文の番号を打っても拒否され、`[REMOVED]` として記録される(`evidence/vuln/2026-12-20-clear-number-in-audit-log.md`) | `unmask` `denied` `entitlement_missing`: 15、`other_circle`: 1。`access_denied` `denied` `role_missing`: 15。`login` `denied`: 5。理由付きの許された unmask: 2 |
