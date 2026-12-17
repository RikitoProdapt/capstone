# 規模と構成(毎秒 2 万件に向けて)

受ける側のコンポーネントごとに、いまの throughput と、利用記録を毎秒 2 万件さばくために増やすものを書く。
**実測**は手元(4 コア、15GB)で測った値、**推定**は計算した値、**未測定**はまだ測っていないもの。
測った記録は `evidence/load/2026-12-15-checks-bottleneck.md`、`evidence/load/2026-12-15-checks-throughput.md`、
`evidence/load/2026-12-15-checks-vm-20k.md`(VM で全段を同時に動かした)、`evidence/load/2026-12-15-store-loader-20k.md`、`evidence/load/2026-12-16-night-20k.md`。
2026-12-15 時点。測り直したら、ここを書き換える。

前提:

- 「余裕込み」は、止まったあとに溜まった分を取り戻すため、ふだんの 2 倍を捌ける量。
- 検査の加入者ごとの状態は、遅れの許容(window、`CHECKS_SUBSCRIBER_WINDOW_MINUTES`)の分だけ持つ(ADR 0011)。
  window の本番の値は分からない(`_scratch/to-confirm.md`)。状態の量は window × 毎秒の件数で比例して変わる。

## 構成図

毎秒 2 万件が通るのは、file-inbox → file-collector → raw-queue → parse-and-mask → masked-queue → revenue-assurance-checks → store-loader → analytics-store。ほかのコンポーネント(tariff-complaint-ingest、
incident-builder、case-db、document-search、analyst-api、copilot-agent、remediation-executor)は、記録の件数に比例しては動かない。

図とコンポーネントの名前は `docs/architecture.md`(各コンポーネントに実測の数字を書いてある)。

## コンポーネントごと

### file-collector

- 実測: 1 プロセスで毎秒約 18 万行を Kafka に渡す。
- 増やすもの: なし。

### Kafka

- 実測: 毎秒 2.5〜3 万件の出し入れで 0.2〜0.8 コア。ブローカー 1 台で足りる。
- 増やすもの:
  - **パーティションを 4 → 16 以上**。1 つのパーティションは 1 つの読み手しか読めないので、検査や取り込みの読み手を 4 より増やすには
    パーティションを増やす必要がある。運用中に増やすと、加入者がどのパーティションに入るかが変わるので、静かな時間に行う。
  - 保持のディスク: いまの上限(合計約 50GB)は、毎秒 2 万件で生の記録の約 1 時間分。障害から取り戻せる時間に比例して増やす
    (6 時間分なら約 260GB)。

### parse-and-mask

- 実測: 1 コアで毎秒約 2.8 万件(行を読み解く・番号を隠す・形を確かめる)。
- 増やすもの: 1 コア(余裕込み 2 コア)。読み手を増やすには Kafka のパーティションも増やす。

### revenue-assurance-checks ― 最初に詰まる所

- 実測: 加入者ごとの検査が、状態が頭打ちになった後で 1 コアあたり毎秒 6,000〜8,000 件(並列度 2)。ほかの検査(ファイル、ログ、精算、
  退けた行、アラームの足し込み)は軽い。
- 実測(VM、並列度 4、全段を同時に): 毎秒約 2.8 万件(3.6〜4.5 コア)。チェックポイントの同期の段階で 1 回約 2.2 秒止まるので、
  間隔は 60 秒にした(10 秒では時間の約 2 割を取られ、毎秒 2 万件に届かなかった)。RocksDB の裏の手は 4。
- 増やすもの: **3〜4 コア(余裕込み 6〜7 コア)、並列度 4 以上**。状態は加入者ごとに分かれているので、並列度を上げれば処理役ごとに
  分かれる。
- 状態(推定): window 1 時間で約 25GB(window で決まる分 約 22GB、加入者ごとの分 5,000 万人で約 3GB)。window 6 時間なら約 135GB。
  処理役の SSD に状態の約 2 倍、チェックポイントの置き場に状態と同じくらい。
- メモリ: 処理役 2GB では状態の増加とともに速さが落ち、10GB でも緩く落ちた。メモリだけでは決まらないので、処理役 1 台あたり
  8〜10GB を目安にし、台数で状態を分ける。
- 本番の前に決めること: Flink の最大並列度(状態をキーで分ける単位の数。既定 128)。動き始めた後に変えると状態の作り直しになる。

### store-loader → analytics-store(ClickHouse)

- 実測(VM): 1 プロセスで毎秒約 1.1 万件(1 コア)。同じ consumer group で 4 プロセス動かし、約 4.5 万件
  (`evidence/load/2026-12-15-store-loader-20k.md`)。1 回に読む件数は 20,000(ClickHouse は小さな insert を何度もすると遅い)。
- 増やすもの: プロセス(1 つで 1 コア、約 1.1 万件)。パーティションの数まで。
- ClickHouse(推定): 利用を 14 日残すと、毎秒 2 万件で約 240 億行。1 行 30〜50 バイトに圧縮できるとして、ディスク約 1TB。

## 全体の目安(推定)

| | ふだん | 余裕込み |
|---|---|---|
| コア | file-collector 1 + Kafka 1 + parse-and-mask 1 + revenue-assurance-checks 3〜4 + store-loader・analytics-store 2〜3 で約 8〜10 | 約 13〜16 |
| メモリ | revenue-assurance-checks 10〜20GB + ClickHouse・Kafka・ほか 16GB 前後で約 32〜40GB | 検査の台数に比例 |
| ディスク | revenue-assurance-checks 50GB + Kafka 50GB〜 + ClickHouse 約 1TB | 同じ |

VM は 2026-12-15 に Standard_E4as_v5(4 コア、32GB)から Standard_E8s_v5(8 コア、64GB)にした。revenue-assurance-checks は並列度 4、処理役 10GB。8 コアで毎秒 2 万件をふだん流す目安には届くが、取り戻しの余裕(2 倍)には足りない見込み。

## まだ確かめていないこと

- 状態が頭打ちになった後、検査の throughput が一定に保たれるか(入力を途切れさせずに、5,000 万人を見終えるまで流す。数時間)。
- window(1 時間)を満たした後、何時間も流し続けたときの検査の速さ。窓が埋まった後の 30 分では、1 コアあたりの速さは落ちなかった
  (`evidence/load/2026-12-16-night-20k.md`)。送り手が 6〜30 分で落ちるので、何時間もはまだ測れていない。
- チェックポイントの同期の段階(memtable の書き出し)はディスクの速さで決まる。ほかと同じディスクでは 2〜13 秒止まる
  (`evidence/load/2026-12-16-checks-rocksdb.md`)。RocksDB の置き場をほかと分けたディスクにすると減る見込み。
- 全段で同時に溜まりを取り戻すと、8 コアでは CPU が足りない(ClickHouse のマージが 3 コア以上)。取り戻しの余裕には ClickHouse を
  別の機械にするか、コアを増やす。
