# ADR 0004: Mask at intake, and keep the reverse lookup table in a separate vault

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Phone numbers, IMSI, IMEI, cell location and KYC must not reach the LLM, search indexes or logs in plaintext. Per-circle analysis must still work, and approved credits must be applied to the real numbers.

## Options
1. Each component masks just before sending data out.
2. Mask once at intake; pass only masked values after that.
3. Format-preserving encryption (FPE), reversible anywhere with the key.

## Decision
Option 2.
- Tokens are a keyed hash (HMAC-SHA256): same number, same token. Format `98XX-CIRCLE07-SUB_…` keeps the number-range prefix and the circle.
- The token-to-plaintext table is stored encrypted in a separate database (the vault).
- Plaintext exists only in the clear zone ([architecture](../architecture.md)): `file-inbox` (SFTP), `file-collector`, `raw-queue`, `parse-and-mask`, `tariff-complaint-ingest`, `pii-vault`, `remediation-executor`. Only `parse-and-mask` and `tariff-complaint-ingest` pass data to the masked zone, and only masked values.

Why: with option 1, one component that forgets leaks; option 2 shrinks where plaintext goes. With option 3, any key holder can reverse; a hash cannot be reversed, so reversal goes through the vault, where permission is checked and access recorded.

## Trade-offs
- Rotating the key breaks links to past tokens. Key versioning is designed but not built.
- If intake stops, everything downstream stops.
- Names in free text (complaint bodies) evade pattern matching. The complainant's name, address and account number are removed using vault KYC, and runs of two or more capitalised words matching register names become `[NAME]` (`scrub_name_runs` in `docintake/complaints.py`). Names not in the register may remain.

---

<a id="japanese"></a>

# ADR 0004: マスクは取り込みで行い、元に戻す表は別の保管庫に置く

状態: 採用(2026-12-15)

## 背景
電話番号、IMSI、IMEI、セルの位置、KYC は、LLM、検索の索引、ログに平文で出してはならない。circle ごとの分析は続け、承認された補償は実際の番号に対して行う必要がある。

## 選択肢
1. 各コンポーネントが、外に出す直前にマスクする。
2. 取り込みで1回だけマスクし、以降はマスク済みの値だけを流す。
3. 形式を保つ暗号(FPE)で、鍵があればどこでも戻せるようにする。

## 決定
2 を採る。
- トークンは鍵つきハッシュ(HMAC-SHA256)で、同じ番号は同じトークンになる。形 `98XX-CIRCLE07-SUB_…` は番号帯の先頭と circle を残す。
- トークンから平文へ戻す表は、別のデータベース(保管庫)に暗号化して置く。
- 平文があるのは clear zone([architecture](../architecture.md))だけ:`file-inbox`(SFTP)、`file-collector`、`raw-queue`、`parse-and-mask`、`tariff-complaint-ingest`、`pii-vault`、`remediation-executor`。masked zone に渡すのは `parse-and-mask` と `tariff-complaint-ingest` だけで、渡すのはマスク済みの値だけである。

理由:1 は、マスクを忘れたコンポーネントが1つあれば漏れる。2 は平文が届く範囲を狭める。3 は鍵を持つものがどこでも戻せる。ハッシュは戻せないので、戻すには保管庫を通るしかなく、そこで権限を確かめ、記録できる。

## 引き換え
- 鍵を替えると、過去のトークンとつながらなくなる。鍵の世代管理は設計だけで、作っていない。
- 取り込みが止まると、後ろの全部が止まる。
- 自由文(苦情の本文)の氏名は型では見つけられない。申告者の氏名・住所・口座番号は保管庫の KYC で消し、台帳の氏名と合う大文字始まりの語が2つ以上続く箇所は `[NAME]` にする(`docintake/complaints.py` の `scrub_name_runs`)。台帳に無い氏名は残りうる。
