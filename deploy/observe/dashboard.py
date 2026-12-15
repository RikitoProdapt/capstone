"""取り込みの進み具合の画面(Grafana のダッシュボード)を作る。出力は grafana/dashboards/intake.json。

    python3 deploy/observe/dashboard.py

数字の出どころ:
- Kafka の位置(kafka-exporter)
  - 列に入る速さ: トピックの末尾の位置の進み(件/秒)
  - 係の速さ: 係(consumer group)が読み終えた位置の進み(件/秒)。Flink の係はチェックポイントのたびに位置を記録するので、階段状になる
  - たまっている量: 係がまだ読んでいない件数
- Flink(Prometheus reporter): 段ごとの毎秒の件数、忙しさ、詰まり(下流を待っている時間)、チェックポイントの時間
- cAdvisor: コンテナごとの CPU(コア数)とメモリ
"""
import json
from pathlib import Path

GROUPS = {"ra-intake": "parse-and-mask", "ra-checks": "revenue-assurance-checks", "racopilot-loader": "store-loader"}
FILES = "op\\\\.usage\\\\.csv|op\\\\.usage\\\\.fw|op\\\\.settlement"   # file-collector が入れる列


def by_component(expr: str) -> str:
    for group, name in GROUPS.items():
        expr = f'label_replace({expr}, "component", "{name}", "consumergroup", "{group}")'
    return expr


GROUP_SEL = 'consumergroup=~"' + "|".join(GROUPS) + '"'
TOPIC_RATE = 'sum by (topic) (rate(kafka_topic_partition_current_offset{{topic=~"{0}"}}[1m]))'
GROUP_RATE = by_component(f"sum by (consumergroup) (rate(kafka_consumergroup_current_offset{{{GROUP_SEL}}}[1m]))")
COLLECTOR_RATE = ('label_replace(sum(rate(kafka_topic_partition_current_offset{topic=~"' + FILES + '"}[1m])), '
                  '"component", "file-collector", "", "")')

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
panel("stat", "Arriving from the operator (/s)", [('sum(rate(kafka_topic_partition_current_offset{topic=~"op\\\\..*"}[1m]))', "")], 0, 0, 6, 4, color="blue")
panel("stat", "Masked (/s)", [('sum(rate(kafka_topic_partition_current_offset{topic=~"ra\\\\.(usage|recharge|log|settlement)"}[1m]))', "")], 6, 0, 6, 4, color="purple")
panel("stat", "Stored (/s)", [('sum(rate(kafka_consumergroup_current_offset{consumergroup="racopilot-loader"}[1m]))', "")], 12, 0, 6, 4, color="green")
panel("stat", "Backlog (records)", [(f"sum(kafka_consumergroup_lag{{{GROUP_SEL}}})", "")], 18, 0, 6, 4,
      color="orange")
# 2 段目以降: 時間の流れ
panel("timeseries", "Throughput by component (records/s)",
      [(COLLECTOR_RATE, "{{component}}"), (GROUP_RATE, "{{component}}")], 0, 4, 24, 9)
panel("timeseries", "Backlog by component (records not yet read)",
      [(by_component(f"sum by (consumergroup) (kafka_consumergroup_lag{{{GROUP_SEL}}})"), "{{component}}")], 0, 13, 24, 8)
# Flink の段ごと(源の段は入る件数が無いので、出た件数で数える)
STAGE = "sum by (component, task_name) (flink_taskmanager_job_task_{m})"
panel("timeseries", "Flink stages (records/s)",
      [(STAGE.format(m="numRecordsInPerSecond") + " > 0 or " + STAGE.format(m="numRecordsOutPerSecond"), "{{component}} · {{task_name}}")],
      0, 21, 24, 9)
panel("timeseries", "Flink stages busy (% of time, busiest subtask)",
      [("max by (component, task_name) (flink_taskmanager_job_task_busyTimeMsPerSecond) / 10", "{{component}} · {{task_name}}")], 0, 30, 12, 8, unit="percent")
panel("timeseries", "Flink stages back-pressured (% of time, worst subtask)",
      [("max by (component, task_name) (flink_taskmanager_job_task_backPressuredTimeMsPerSecond) / 10", "{{component}} · {{task_name}}")], 12, 30, 12, 8, unit="percent")
panel("timeseries", "Checkpoint duration",
      [("max by (component) (flink_jobmanager_job_lastCheckpointDuration >= 0)", "{{component}}")], 0, 38, 12, 7, unit="ms")
panel("timeseries", "Checkpoint size",
      [("max by (component) (flink_jobmanager_job_lastCheckpointSize >= 0)", "{{component}}")], 12, 38, 12, 7, unit="bytes")
# コンテナごと
panel("timeseries", "CPU by container (cores)",
      [("sum by (service) (rate(container_cpu_usage_seconds_total[1m]))", "{{service}}")], 0, 45, 12, 9, unit="none", decimals=2)
panel("timeseries", "Memory by container",
      [("sum by (service) (container_memory_working_set_bytes)", "{{service}}")], 12, 45, 12, 9, unit="bytes")
panel("timeseries", "Arriving from the operator by queue (records/s)", [(TOPIC_RATE.format("op\\\\..*"), "{{topic}}")], 0, 54, 12, 8)
panel("timeseries", "Masked queues (records/s)",
      [(TOPIC_RATE.format("ra\\\\.(usage|recharge|log|settlement|file|reject|rerate|tariff)"), "{{topic}}")], 12, 54, 12, 8)
panel("timeseries", "Findings and alarms (per minute)",
      [('60 * ' + TOPIC_RATE.format("ra\\\\.(finding|alarm)"), "{{topic}}")], 0, 62, 24, 7)

dashboard = {
    "uid": "intake", "title": "Intake and throughput", "editable": False, "refresh": "5s",
    "time": {"from": "now-30m", "to": "now"}, "timezone": "utc", "schemaVersion": 41, "tags": ["pipeline"],
    "panels": panels,
}
out = Path(__file__).parent / "grafana" / "dashboards" / "intake.json"
out.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n")
print(out)
