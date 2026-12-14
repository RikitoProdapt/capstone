package racopilot.pipeline.intake;

import java.util.List;
import org.apache.flink.api.common.eventtime.WatermarkStrategy;
import org.apache.flink.streaming.api.datastream.DataStream;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.EnvFactory;
import racopilot.pipeline.common.KafkaIo;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.Topics;

/**
 * intake ジョブのエントリポイント。clear zone で動かす。
 * 環境変数: KAFKA_BOOTSTRAP, MASK_KEY_FILE, REF_DIR, PIPELINE_PARALLELISM, CHECKPOINT_DIR,
 * CHECKPOINT_INTERVAL_MS, STATE_BACKEND。
 */
public final class IntakeJob {
    private IntakeJob() {}

    public static final String NAME = "ra-intake";
    public static final List<String> INPUT_TOPICS = List.of(Topics.OP_USAGE_CSV, Topics.OP_USAGE_FW,
            Topics.OP_RECHARGE, Topics.OP_LOG, Topics.OP_SETTLEMENT);

    public static void main(String[] args) throws Exception {
        IntakeSettings settings = IntakeSettings.fromEnv(System.getenv());
        StreamExecutionEnvironment env = EnvFactory.cluster(settings, NAME);
        define(env, settings);
        env.execute(NAME);
    }

    /** Kafka の入力と出力をつないだジョブを env に定義する。 */
    public static void define(StreamExecutionEnvironment env, IntakeSettings settings) {
        DataStream<KafkaMsg> in = env
                .fromSource(KafkaIo.source(settings, settings.groupId, INPUT_TOPICS, false),
                        WatermarkStrategy.noWatermarks(), "op-topics")
                .uid("intake-source");
        IntakeTopology.build(in, settings, Clock.SYSTEM)
                .sinkTo(KafkaIo.sink(settings, settings.transactionalIdPrefix))
                .uid("intake-sink").name("ra-topics");
    }
}
