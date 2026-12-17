package racopilot.pipeline.checks;

import org.apache.flink.api.common.typeinfo.TypeInformation;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.streaming.api.datastream.DataStream;
import org.apache.flink.streaming.api.datastream.SingleOutputStreamOperator;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.SettleEvent;
import racopilot.pipeline.checks.Model.SubEvent;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.OutRecord;

/**
 * checks の流れ。入力と出力を外から渡せるようにしてある(テストでは Kafka の代わりに並びを渡す)。
 *
 * <pre>
 * ra.* ─ Router ─┬─ 利用・チャージ ─ keyBy(sub_token) ─┐
 *                ├─ ra.tariff ─ broadcast ────────────┴─ SubscriberChecks ─┬─ finding
 *                │                                         └─ 相手つきの利用 ─┐
 *                ├─ 精算の行、精算ファイルの末尾行 ── keyBy(相手・日) ─ SettlementChecks ─ finding
 *                ├─ ファイル ── keyBy(流れ + 装置) ─ OriginChecks ─ finding
 *                ├─ ログ ───── keyBy(ne_token) ─── LogChecks ──── finding
 *                └─ 退けた行 ─ keyBy(ファイル) ──── RejectChecks ─ finding
 * finding ─┬─ ra.finding
 *          └─ keyBy(alarm_id) ─ AlarmAggregator ─ ra.alarm
 * </pre>
 */
public final class ChecksTopology {
    private ChecksTopology() {}

    public static DataStream<OutRecord> build(DataStream<KafkaMsg> in, ChecksSettings settings, Clock clock) {
        // 入力と同じ並列度でつなぐ(間で配り直すと、キーごとの順序が崩れる)
        SingleOutputStreamOperator<SubEvent> routed = in.process(new Router(clock))
                .setParallelism(in.getParallelism()).name("route");

        SingleOutputStreamOperator<FindingUpdate> subscriber = routed
                .keyBy(SubEvent::subToken, Types.STRING)
                .connect(routed.getSideOutput(Router.TARIFFS).broadcast(SubscriberChecks.TARIFFS))
                .process(new SubscriberChecks(settings, clock))
                .uid("checks-subscriber").name("subscriber-checks");

        DataStream<SettleEvent> settleEvents = subscriber.getSideOutput(SubscriberChecks.PARTNER_USAGE)
                .map(SettleEvent::of).returns(TypeInformation.of(SettleEvent.class)).name("partner-usage")
                .union(routed.getSideOutput(Router.SETTLEMENTS)
                        .map(SettleEvent::of).returns(TypeInformation.of(SettleEvent.class)).name("settlement-lines"),
                        routed.getSideOutput(Router.SETTLEMENT_EVENTS));
        DataStream<FindingUpdate> settlement = settleEvents
                .keyBy(SettleEvent::key, Types.STRING)
                .process(new SmallChecks.SettlementChecks(settings, clock))
                .uid("checks-settlement").name("settlement-checks");

        DataStream<FindingUpdate> files = routed.getSideOutput(Router.FILES)
                .keyBy(Model.FileEvent::origin, Types.STRING)
                .process(new OriginChecks(settings, clock))
                .uid("checks-origin").name("file-checks");

        DataStream<FindingUpdate> logs = routed.getSideOutput(Router.LOGS)
                .keyBy(l -> l.neToken, Types.STRING)
                .process(new SmallChecks.LogChecks(settings, clock))
                .uid("checks-log").name("log-checks");

        DataStream<FindingUpdate> rejects = routed.getSideOutput(Router.REJECTS)
                .keyBy(r -> r.sourceFile != null ? r.source + "|" + r.sourceFile : r.source, Types.STRING)
                .process(new SmallChecks.RejectChecks(settings, clock))
                .uid("checks-reject").name("reject-checks");

        DataStream<FindingUpdate> all = subscriber.union(settlement, files, logs, rejects,
                routed.getSideOutput(Router.UNREADABLE));

        DataStream<OutRecord> findings = all.map(u -> Findings.toRecord(u.finding))
                .returns(TypeInformation.of(OutRecord.class)).name("finding-json");
        DataStream<OutRecord> alarms = all
                .keyBy(u -> u.alarmId, Types.STRING)
                .process(new AlarmAggregator(settings))
                .uid("checks-alarm").name("alarm-aggregate");
        return findings.union(alarms);
    }
}
