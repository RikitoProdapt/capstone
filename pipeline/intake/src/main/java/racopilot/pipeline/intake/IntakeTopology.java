package racopilot.pipeline.intake;

import org.apache.flink.streaming.api.datastream.DataStream;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.OutRecord;

/**
 * intake の流れ。入力と出力を外から渡せるようにしてある(テストでは Kafka の代わりに並びを渡す)。
 *
 * <pre>
 * op.* ─┬─ 利用・精算 ─ keyBy(トピック + ファイルのキー) ─ FileScoped ─┐
 *       └─ チャージ・ログ ───────────────────────── Stateless ──┴─ ra.* / eval.label
 * </pre>
 */
public final class IntakeTopology {
    private IntakeTopology() {}

    public static DataStream<OutRecord> build(DataStream<KafkaMsg> in, IntakeSettings settings, Clock clock) {
        DataStream<OutRecord> files = in
                // 振り分けは入力と同じ並列度でつなぐ。間で配り直すと、ファイルの中の行の順序が崩れる。
                .filter(m -> IntakeProcessor.needsFileContext(m.topic)).setParallelism(in.getParallelism()).name("files-only")
                .keyBy(m -> m.topic + "\u001F" + (m.key == null ? "" : m.key))
                .process(new IntakeFunctions.FileScoped(settings, clock))
                .uid("intake-file-scoped").name("parse-mask-files");
        DataStream<OutRecord> others = in
                .filter(m -> !IntakeProcessor.needsFileContext(m.topic)).setParallelism(in.getParallelism()).name("recharge-log-only")
                .flatMap(new IntakeFunctions.Stateless(settings, clock))
                .uid("intake-stateless").name("parse-mask-recharge-log");
        return files.union(others);
    }
}
