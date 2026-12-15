# PostgreSQL の形を当てる(Flyway)。版のファイル(store/postgres/migrations)はイメージに焼く。
# 焼くので、デプロイでイメージを作り直せば、いまのリポジトリの版が当たる(ボリュームの指す先が古いままになることがない)。
FROM flyway/flyway:13.13.0-alpine
COPY store/postgres/migrations /flyway/migrations
# 秘密はファイル(compose の secrets)で受け取り、環境変数 FLYWAY_PASSWORD にして渡す。
# 版の名前の誤り(V1_init.sql など)は黙って飛ばされるので、断る。
ENV FLYWAY_VALIDATE_MIGRATION_NAMING=true
ENTRYPOINT ["/bin/sh", "-c", "FLYWAY_PASSWORD=\"$(cat \"$FLYWAY_PASSWORD_FILE\")\" exec flyway \"$@\"", "flyway"]
CMD ["migrate"]
