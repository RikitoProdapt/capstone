package racopilot.pipeline.checks;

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
 * checks ジョブの入口。マスク済みの側で動かす。マスクの鍵も参照表も読まない。
 * 環境変数: KAFKA_BOOTSTRAP, PIPELINE_PARALLELISM, CHECKPOINT_DIR, CHECKPOINT_INTERVAL_MS, STATE_BACKEND,
 * CHECKS_RETENTION_HOURS ほか(ChecksSettings)。
 */
public final class ChecksJob {
    private ChecksJob() {}

    public static final String NAME = "ra-checks";
    /** eval.label は読まない。 */
    public static final List<String> INPUT_TOPICS = List.of(Topics.RA_USAGE, Topics.RA_RECHARGE, Topics.RA_FILE,
            Topics.RA_LOG, Topics.RA_SETTLEMENT, Topics.RA_REJECT, Topics.RA_TARIFF);

    public static void main(String[] args) throws Exception {
        ChecksSettings settings = ChecksSettings.fromEnv(System.getenv());
        StreamExecutionEnvironment env = EnvFactory.cluster(settings, NAME);
        define(env, settings);
        env.execute(NAME);
    }

    /** Kafka の入力と出力をつないだジョブを env に定義する。読む側は read_committed。 */
    public static void define(StreamExecutionEnvironment env, ChecksSettings settings) {
        DataStream<KafkaMsg> in = env
                .fromSource(KafkaIo.source(settings, settings.groupId, INPUT_TOPICS, true),
                        WatermarkStrategy.noWatermarks(), "ra-topics")
                .uid("checks-source");
        ChecksTopology.build(in, settings, Clock.SYSTEM)
                .sinkTo(KafkaIo.sink(settings, settings.transactionalIdPrefix))
                .uid("checks-sink").name("finding-alarm");
    }
}
