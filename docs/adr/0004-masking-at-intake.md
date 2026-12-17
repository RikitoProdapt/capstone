# ADR 0004: Mask at intake, and keep the reverse lookup table in a separate vault

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
Phone numbers, IMSI, IMEI, cell location and KYC must not appear as clear data in the LLM, search indexes, or logs. At the same time, we want to keep per-circle analysis. Approved credits need to be applied to the actual numbers.

## Options
1. Each component masks just before sending data out.
2. Mask only once at intake, and from then on pass only masked values.
3. Use format-preserving encryption (FPE) so that values can be reversed anywhere with the key.

## Decision
We adopt option 2.
- Tokens are generated with a keyed hash (HMAC-SHA256). The same number always yields the same token. The format is `98XX-CIRCLE07-SUB_…`, retaining the prefix of the operator's number range and the circle.
- The table that maps tokens back to plaintext is stored encrypted in a separate database (the vault).
- Clear data exists only in the clear zone (`docs/architecture.md`): the landing zone (`file-inbox`, SFTP), `file-collector`, `raw-queue`, `parse-and-mask`, `tariff-complaint-ingest`, `pii-vault` and `remediation-executor`. Of these, only `parse-and-mask` and `tariff-complaint-ingest` pass data to the masked zone, and only masked values.

## Rationale
- With 1, a single component that forgets to mask causes a leak. 2 narrows the very scope that clear data reaches.
- With 3, any component holding the key can reverse values anywhere. A hash cannot be reversed even with the key. The only way to reverse is to ask the vault, where permissions can be checked and access recorded.

## Trade-offs
- Rotating the key breaks the link to past tokens. Key version management exists only as a design and is not built in the prototype.
- If intake stops, everything downstream stops.
- Names written in free text (complaint bodies) cannot be found by pattern matching. The complaining subscriber's name, address and account number are looked up in the KYC held in the vault and removed, and runs of two or more capitalised words that appear in names in the register are replaced with `[NAME]` (`scrub_name_runs` in `docintake/complaints.py`). Names that do not appear in the register may remain.

---

<a id="japanese"></a>

# ADR 0004: マスクは取り込みで行い、元に戻す表は別の保管庫に置く

状態: 採用(2026-12-15)

## 背景
電話番号、IMSI、IMEI、セルの位置、KYC は、LLM、検索の索引、ログに平文で出してはならない。一方で、circle ごとの分析は続けたい。承認された補償は、実際の番号に対して行う必要がある。

## 選択肢
1. 各コンポーネントが、外に出す直前にマスクする。
2. 取り込みで1回だけマスクし、以降はマスク済みの値だけを流す。
3. 形式を保つ暗号(FPE)で、鍵があればどこでも戻せるようにする。

## 決定
2 を採る。
- トークンは鍵つきハッシュ(HMAC-SHA256)で作る。同じ番号は必ず同じトークンになる。形は `98XX-CIRCLE07-SUB_…` で、事業者の番号帯の先頭と circle を残す。
- トークンから平文へ戻す表は、別のデータベース(保管庫)に暗号化して置く。
- 平文があるのは clear zone(`docs/architecture.md`)だけである。受け口(`file-inbox`、SFTP)、`file-collector`、`raw-queue`、`parse-and-mask`、`tariff-complaint-ingest`、`pii-vault`、`remediation-executor`。このうち masked zone に渡すのは `parse-and-mask` と `tariff-complaint-ingest` だけで、渡すのはマスク済みの値だけである。

## 理由
- 1 は、マスクを忘れたコンポーネントが1つあれば漏れる。2 は、平文が届く範囲そのものを狭くする。
- 3 は、鍵を持つコンポーネントがどこでも戻せてしまう。ハッシュは鍵があっても戻せない。戻すには保管庫に聞くしかなく、そこで権限の確認と記録ができる。

## 引き換え
- 鍵を替えると、過去のトークンとつながらなくなる。鍵の世代管理は設計だけで、試作では作っていない。
- 取り込みが止まると、後ろの全部が止まる。
- 自由文(苦情の本文)に書かれた氏名は、型では見つけられない。申告した加入者の氏名・住所・口座番号は保管庫の KYC から引いて消し、台帳の氏名に出てくる語が大文字始まりで2つ以上続く箇所は `[NAME]` にする(`docintake/complaints.py` の `scrub_name_runs`)。台帳に無い氏名は残りうる。
