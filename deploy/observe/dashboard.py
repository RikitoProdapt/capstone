"""取り込みの進み具合の画面(Grafana のダッシュボード)を作る。出力は grafana/dashboards/intake.json。

    python3 deploy/observe/dashboard.py

速さは、部品が自分で数えた件数から出す(毎秒の実際の件数。チェックポイントや係の位置の記録には縛られない)。
- file-collector、store-loader、incident-builder: 自分で数えた件数と時間(racopilot.metrics)
- parse-and-mask、revenue-assurance-checks(Flink): 演算子ごとの件数(Prometheus reporter)。源は出した件数、ほかは入った件数
- 読み残し: Flink は列の末尾の位置(kafka-exporter)と、源がいま読んでいる位置の差。store-loader は係の位置の差
  (バッチごとに位置を記録するので遅れない)。Flink の係の位置はチェックポイント(checks は 60 秒)ごとにしか進まないので使わない
- cAdvisor: コンテナごとの CPU(コア数)とメモリ
Flink のラベルの値は、英数字以外が `_` になる(トピック ra.usage → ra_usage、演算子 Source: op-topics → Source:_op_topics)。
"""
import json
from pathlib import Path

W = "[30s]"   # 速さを平らす幅。取るのは 5 秒ごと
OP = "flink_taskmanager_job_task_operator_"


def flink_read(component: str) -> str:
    """Flink の部品が列から読む速さ(源の演算子が出した件数)。"""
    return f'sum(rate({OP}numRecordsOut{{component="{component}", operator_name=~"Source:.*"}}{W}))'


def flink_operators(component: str) -> str:
    """演算子ごとの速さ。源は出した件数、ほかは入った件数(Committer は書いた件数ではないので除く)。"""
    sel = f'component="{component}"'
    return (f'sum by (operator_name) (rate({OP}numRecordsIn{{{sel}, operator_name!~"Source:.*|.*Committer"}}{W})) or '
            f'sum by (operator_name) (rate({OP}numRecordsOut{{{sel}, operator_name=~"Source:.*"}}{W}))')


# Flink の読み残し: 列の末尾 − 源がいま読んでいる位置(パーティションごと。まだ読んでいないパーティションは -1 なので除く)。
# 列の末尾のトピック名は、Prometheus が Flink の形にしたもの(flink_topic。prometheus.yml)
FLINK_BACKLOG = ('sum by (component) (label_replace(max by (flink_topic, partition) (kafka_topic_partition_current_offset), '
                 '"topic", "$1", "flink_topic", "(.*)") - on (topic, partition) group_right '
                 f"max by (topic, partition, component) ({OP}KafkaSourceReader_topic_partition_currentOffset >= 0))")
LOADER_BACKLOG = ('label_replace(sum(kafka_consumergroup_lag{consumergroup="racopilot-loader"}), '
                  '"component", "store-loader", "", "")')
TOPIC_RATE = 'sum by (topic) (rate(kafka_topic_partition_current_offset{{topic=~"{0}"}}' + W + '))'
ARRIVING = 'sum(rate(kafka_topic_partition_current_offset{topic=~"op\\\\..*"}' + W + '))'
STORED = 'sum(rate(racopilot_loader_records_total{outcome="ok"}' + W + '))'

panels = []


def panel(kind, title, targets, x, y, w, h, unit="short", decimals=0, **extra):
    p = {
        "id": len(panels) + 1, "type": kind, "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "datasource": {"type": "prometheus", "uid": "prometheus"},
        "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": lf, "datasource": {"type": "prometheus", "uid": "prometheus"}}
                    for i, (e, lf) in enumerate(targets)],
        "fieldConfig": {"defaults": {"unit": unit, "decimals": decimals}, "overrides": []},
    }
    if kind == "timeseries":
        p["fieldConfig"]["defaults"]["custom"] = {"lineWidth": 2, "fillOpacity": 12, "showPoints": "never", "spanNulls": True}
        p["options"] = {"legend": {"displayMode": "table", "placement": "right", "calcs": ["lastNotNull", "max"]},
                        "tooltip": {"mode": "multi", "sort": "desc"}}
    if kind == "stat":
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area", "textMode": "value"}
        p["fieldConfig"]["defaults"]["color"] = {"mode": "fixed", "fixedColor": extra.pop("color", "blue")}
    p.update(extra)
    panels.append(p)


# 1 段目: いまの速さ
panel("stat", "Arriving from the operator (/s)", [(ARRIVING, "")], 0, 0, 6, 4, color="blue")
panel("stat", "Masked (/s)", [(f'sum(rate({OP}numRecordsIn{{component="parse-and-mask", operator_name=~".*Writer"}}{W}))', "")],
      6, 0, 6, 4, color="purple")
panel("stat", "Stored (/s)", [(STORED, "")], 12, 0, 6, 4, color="green")
panel("stat", "Backlog (records)", [(f"sum({FLINK_BACKLOG}) + sum({LOADER_BACKLOG})", "")], 18, 0, 6, 4, color="orange")
# 2 段目: 部品ごと
panel("timeseries", "Throughput by component (records/s read)", [
    (ARRIVING, "arriving (op.*)"),
    (f"sum(rate(racopilot_collector_lines_total{W}))", "file-collector"),
    (flink_read("parse-and-mask"), "parse-and-mask"),
    (flink_read("revenue-assurance-checks"), "revenue-assurance-checks"),
    (STORED, "store-loader"),
], 0, 4, 24, 9)
panel("timeseries", "Backlog by component (records not yet read)",
      [(FLINK_BACKLOG, "{{component}}"), (LOADER_BACKLOG, "{{component}}")], 0, 13, 16, 8)
panel("timeseries", "file-collector: files waiting in the inbox",
      [("sum(racopilot_collector_inbox_files)", "files")], 16, 13, 8, 8)
# 部品の中: 演算子ごと、書き先ごと
panel("timeseries", "parse-and-mask by operator (records/s)",
      [(flink_operators("parse-and-mask"), "{{operator_name}}")], 0, 21, 12, 9)
panel("timeseries", "revenue-assurance-checks by operator (records/s)",
      [(flink_operators("revenue-assurance-checks"), "{{operator_name}}")], 12, 21, 12, 9)
panel("timeseries", "file-collector by queue (lines/s)",
      [(f"sum by (topic) (rate(racopilot_collector_lines_total{W}))", "{{topic}}")], 0, 30, 8, 8)
panel("timeseries", "store-loader by stream (records/s)",
      [(f'sum by (topic) (rate(racopilot_loader_records_total{{outcome="ok"}}{W}))', "{{topic}}"),
       (f'sum by (topic) (rate(racopilot_loader_records_total{{outcome="unreadable"}}{W})) > 0', "{{topic}} unreadable")],
      8, 30, 8, 8)
panel("timeseries", "store-loader write time per batch (p95)",
      [("histogram_quantile(0.95, sum by (le, store) (rate(racopilot_loader_write_seconds_bucket[1m])))", "{{store}}")],
      16, 30, 8, 8, unit="s", decimals=2)
panel("timeseries", "incident-builder runs (per minute) and duration", [
    ("60 * sum by (outcome) (rate(racopilot_incident_builder_runs_total[1m]))", "runs {{outcome}}"),
    ("sum(rate(racopilot_incident_builder_seconds_sum[5m])) / sum(rate(racopilot_incident_builder_seconds_count[5m]))", "seconds per run"),
], 0, 38, 12, 7, decimals=1)
panel("timeseries", "Alarms changed in the case-db (per minute)",
      [(f"60 * sum(rate(racopilot_loader_alarms_changed_total{W}))", "alarms")], 12, 38, 12, 7)
# Flink の段の忙しさと詰まり、チェックポイント
panel("timeseries", "Flink stages busy (% of time, busiest subtask)",
      [("max by (component, task_name) (flink_taskmanager_job_task_busyTimeMsPerSecond) / 10", "{{component}} · {{task_name}}")], 0, 45, 12, 8, unit="percent")
panel("timeseries", "Flink stages back-pressured (% of time, worst subtask)",
      [("max by (component, task_name) (flink_taskmanager_job_task_backPressuredTimeMsPerSecond) / 10", "{{component}} · {{task_name}}")], 12, 45, 12, 8, unit="percent")
panel("timeseries", "Checkpoint duration",
      [("max by (component) (flink_jobmanager_job_lastCheckpointDuration >= 0)", "{{component}}")], 0, 53, 12, 7, unit="ms")
panel("timeseries", "Checkpoint size",
      [("max by (component) (flink_jobmanager_job_lastCheckpointSize >= 0)", "{{component}}")], 12, 53, 12, 7, unit="bytes")
# コンテナごと
panel("timeseries", "CPU by container (cores)",
      [("sum by (service) (rate(container_cpu_usage_seconds_total[1m]))", "{{service}}")], 0, 60, 12, 9, unit="none", decimals=2)
panel("timeseries", "Memory by container",
      [("sum by (service) (container_memory_working_set_bytes)", "{{service}}")], 12, 60, 12, 9, unit="bytes")
panel("timeseries", "Arriving from the operator by queue (records/s)", [(TOPIC_RATE.format("op\\\\..*"), "{{topic}}")], 0, 69, 12, 8)
panel("timeseries", "Masked queues (records/s)",
      [(TOPIC_RATE.format("ra\\\\.(usage|recharge|log|settlement|file|reject|rerate|tariff)"), "{{topic}}")], 12, 69, 12, 8)
panel("timeseries", "Findings and alarms (per minute)",
      [('60 * ' + TOPIC_RATE.format("ra\\\\.(finding|alarm)"), "{{topic}}")], 0, 77, 24, 7)

dashboard = {
    "uid": "intake", "title": "Intake and throughput", "editable": False, "refresh": "5s",
    "time": {"from": "now-30m", "to": "now"}, "timezone": "utc", "schemaVersion": 41, "tags": ["pipeline"],
    "panels": panels,
}
out = Path(__file__).parent / "grafana" / "dashboards" / "intake.json"
out.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n")
print(out)
