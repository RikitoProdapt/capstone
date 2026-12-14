#!/usr/bin/env bash
# この PC で Kafka を直接起動する(コンテナなし)。使い方: deploy/local/kafka.sh start|stop|reset|create-topics|topics
set -euo pipefail
cd "$(dirname "$0")/../.."
K=.tools/kafka_2.13-4.4.0
CP="$K/libs/*"
PIDFILE=data/runtime/kafka.pid
case "${1:-}" in
  start)
    mkdir -p data/runtime/kafka
    if [ ! -f data/runtime/kafka/meta.properties ]; then
      ID=$(java -cp "$CP" kafka.tools.StorageTool random-uuid | tail -1)
      java -cp "$CP" kafka.tools.StorageTool format -t "$ID" -c deploy/local/kafka.properties >/dev/null
    fi
    java -Xmx768m -Dkafka.logs.dir=data/runtime/kafka-logs "-Dlog4j2.configurationFile=file:$K/config/log4j2.yaml" -cp "$CP" kafka.Kafka deploy/local/kafka.properties \
      > data/runtime/kafka.log 2>&1 &
    echo $! > "$PIDFILE"
    for _ in $(seq 1 60); do
      if java -cp "$CP" org.apache.kafka.tools.TopicCommand --bootstrap-server localhost:9092 --list >/dev/null 2>&1; then
        "$0" create-topics; echo "kafka: 起動した"; exit 0
      fi
      sleep 2
    done
    echo "kafka: 起動を確認できなかった。data/runtime/kafka.log を見ること" >&2; exit 1 ;;
  stop)
    if [ -f "$PIDFILE" ]; then kill "$(cat "$PIDFILE")" 2>/dev/null || true; rm -f "$PIDFILE"; fi
    echo "kafka: 止めた" ;;
  reset)
    "$0" stop; sleep 3; rm -rf data/runtime/kafka; echo "kafka: 保存領域を消した" ;;
  create-topics)   # 読む側が先に起きても落ちないよう、先に作る。既にあれば何もしない
    for t in op.usage.csv op.usage.fw op.recharge op.log op.settlement \
             ra.usage ra.recharge ra.file ra.log ra.settlement ra.reject ra.tariff ra.finding ra.alarm eval.label; do
      java -cp "$CP" org.apache.kafka.tools.TopicCommand --bootstrap-server localhost:9092 \
        --create --if-not-exists --topic "$t" --partitions 4 --replication-factor 1 >/dev/null
    done ;;
  topics)
    java -cp "$CP" org.apache.kafka.tools.TopicCommand --bootstrap-server localhost:9092 --list ;;
  *) echo "使い方: $0 start|stop|reset|create-topics|topics" >&2; exit 2 ;;
esac
