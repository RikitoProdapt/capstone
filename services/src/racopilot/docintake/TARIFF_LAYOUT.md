# タリフ PDF の決まり(docintake が読める形)

`landing/tariffs/*.pdf` は、1ファイルが1つのタリフの1つの版。文字は PDF から取り出せること(画像の PDF は読めない)。
`racopilot.docintake.tariffs` は pypdf で文字を取り出し、下の決まりで読む。合わない PDF は取り込まずに
「拒否」として記録する(ログにはファイル名と理由の符号だけを書き、中身は書かない)。

simulator の `opsim/tariffdoc.py` が作る PDF と、`services/tests/data_fixtures.py` が作る PDF の両方がこの決まりに合う。

## 1. 見出しの項目

1行に1項目。`ラベル: 値` の形(コロンは無くてもよい。大文字と小文字は区別しない)。料金表より前でも後でもよい。

| 項目 | ラベル(どれか) | 値 | 必須 |
|---|---|---|---|
| tariff_id | `Tariff ID` | 英数字と `-` `_` | 必須 |
| name | `Name` / `Tariff Name` / `Plan Name`、または題名の行 `Prepaid Tariff Document: <name>` | 行末まで | 無ければ tariff_id |
| doc_version | `Version` / `Document version` | `3` か `4.3` の形(`v3` も可) | 必須 |
| effective_from | `Effective from` | `YYYY-MM-DD` か `YYYY-MM-DDTHH:MM:SSZ`(日付だけなら UTC の 0 時) | 必須 |
| circles | `Circles` / `Service areas` | カンマ区切り。行末がカンマなら次の行に続く | 無ければ空 |
| pack_price | `Pack price` | 数値。前に `Rs` `INR` が付いてもよい | 無ければ null |
| zero_rated_groups | `Zero-rated groups` / `Zero-rated rating groups` | カンマ区切り。無いときは `none` | 無ければ空 |

## 2. 料金表

見出しの行は `Service | Rating group | Unit | Unit size | Price per unit`(後ろに `(Rs)` などが付いてもよい)。
その下に、1行に1つの料金。5つの欄をこの順に並べる。

```
voice    local      sec   60    0.50
data     default    KB    1024  0.25
roaming  roam-data  KB    10    0.05
```

- service: `voice` `sms` `data` `roaming`
- rating group: 英小文字で始まり、英小文字・数字・`-`
- unit: 英字(`sec` `count` `KB` など。書いてあるとおりに取り込む)
- unit size: 正の整数
- price per unit: 0 以上の数値

料金が1行も読めない PDF は拒否する。同じ rating group が2回出てくる PDF も拒否する。

## 3. 条項

`Terms and conditions` という見出しの行の後ろが条項。番号の付け方は2通りのどちらか。

- 通し番号: 行の先頭が `1. 本文`、`2. 本文` …(1から順に増える)。
- 節と項: 節の見出しが `1. Scope`、項が `1.1 本文`、`1.2 本文`、`2.1 本文` …。節の見出しは項の本文の前に `[Scope]` として付ける。

次の番号の行が来るまでの行は、同じ条項の続きとして1つにつなぐ。番号が順番どおりでない行(本文が折り返されて、
たまたま数字で始まった行)は続きとして扱う。条項のページ番号は、その条項が始まったページ(1始まり)。

## 4. 取り込んだ後の形

版の扱い: 業務の置き場の `tariff.doc_version` は整数の列なので、`3` は 3、`4.3` は 4003(= 4×1000 + 3)にして入れる。
`ra.tariff` の `doc_version` も同じ整数。書いてあるとおりの版(`4.3`)は、`tariff_change.version`、条項の ID、
`document` の題名と出典に使う。

- `ra.tariff`(Kafka。キーは tariff_id)と、業務の置き場の `tariff`:docs/contracts.md 5章の形。
  `clauses[].clause_id` は `<tariff_id>-v<書いてあるとおりの版>-<番号>`。
- `tariff_change`:`kind='document'`、`version=<書いてあるとおりの版>`、`changed_at=effective_from`、`source=<ファイル名>`。
- `document`:条項ごとに1行(`kind='tariff_clause'`、`plan=tariff_id`、`source_ref='<ファイル名> p.<ページ> §<番号>'`)。
  料金表も1行にして入れる(`…:rates`)。

## 5. 拒否の理由の符号

`unreadable`(PDF として開けない、文字が無い)、`missing_tariff_id`、`missing_version`、`missing_effective_from`、
`bad_effective_from`、`no_rates`、`duplicate_rate`、`bad_rate`。
