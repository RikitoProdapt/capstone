# PostgreSQL の形(Flyway の版)

業務のストア(`ra`)と保管庫(`vault`)は、別々のデータベース。どちらも形は Flyway のバージョン付きの版で当てる。

| データベース | 版の置き場 | 当てるもの(compose) |
|---|---|---|
| 業務のストア `ra`(`postgres`) | `migrations/ra/` | `migrate` |
| 保管庫 `vault`(`vault-postgres`) | `migrations/vault/` | `vault-migrate` |

- `migrate` と `vault-migrate` は1回流して終わる(イメージは `deploy/docker/migrate.Dockerfile`。版はイメージに焼く)。
  DB を使う部品(`api`、`loader`、`executor`、`vault`、`seed`、`docintake`)は、これが成功してから起きる
  (`depends_on: … condition: service_completed_successfully`)。失敗すれば部品は起きない。
- 当たった版は DB の `flyway_schema_history` に残る。いまの版は `docker compose -f deploy/compose.yaml run --rm migrate info`。
- 試験(`services/tests/conftest.py`)は、同じファイルを同じ順に、`racopilot.db.apply_migrations` で空のひな型の DB に流す。
  Flyway(Java)を試験から呼ばないのは、試験に要るのを PostgreSQL だけにしておくため。違いは Flyway の履歴の表だけで、
  形は同じになる(2026-12-15 に pg_dump で比べた)。

## 形を変える決まり

1. **新しい版のファイルを足す。** 名前は `V<次の番号>__<何をするか>.sql`(例 `V3__incident_priority.sql`)。番号は整数で、
   いま一番大きい番号の次。名前の形が違うファイルは、Flyway も試験も断る。
2. **既に当たった版は書き換えない。消さない。並べ替えない。** develop に入った版は、どこかの DB(VM、ほかのスレッドの試験環境)に
   当たったものとして扱う。Flyway は当たった版の中身の checksum を持っていて、変わっていると `migrate` を断り、部品が起きなくなる。
   誤りを直すのも、次の版で行う。
3. **版は素の SQL で書く。** `IF NOT EXISTS` などで「何度流しても壊れない」形にはしない(1つの版は1つの DB に1回だけ当たる)。
   版ごとに1つのトランザクションで流れるので、途中で落ちれば、その版は丸ごと当たらない。
   `CREATE INDEX CONCURRENTLY` のようにトランザクションの中で流せない文は、その版だけで1つのファイルにし、Flyway の
   スクリプトの設定(`V…__….sql.conf` に `executeInTransaction=false`)を付ける。
4. **データを持つ表を壊す変更(列や表を消す、型を変える)は、読む側のコードを先に直してから**、別の版で行う。
   消す版を当てると、前の版のコードは動かない(戻すときに困る)。
5. 足した版は、`services` の試験(新しいひな型で全部の版が流れる)と、`docker compose … up migrate` で確かめる。
   develop に入れて VM に載せると、次のデプロイで `migrate` が当てる(`deploy/azure/vm-deploy.sh`)。

## これまでの版

| 版 | 中身 |
|---|---|
| ra V1 | 初めの形。2026-12-15 のコミット 1ae616b の `schema.sql` が当てていた形と同じ(VM の DB はここで baseline した) |
| ra V2 | 番号の割り当て直し: `subscriber_profile.holder_since` `deactivated_at`、`adjustment_item.charged_from` `held_reason`、状態 `held` |
| ra V3 | 単発と一括の補償の重なり: `adjustment_item.netted`(一括が差し引いた、既に払う単発の補償の額) |
| ra V4 | 人がまとめたインシデント: `incident_merge`(検知が、まとめ先のアラームを含むグループを1つにつなぐ) |
| ra V5 | 人が分けたインシデント: `incident_split`(検知が、条件に合うアラームを別のグループにする) |
| ra V6 | 対象ごとの失敗の理由: `adjustment_item.failure_reason` `failure_http_status` |
| vault V1 | 初めの形(`token_map`、`subscriber_kyc`) |
