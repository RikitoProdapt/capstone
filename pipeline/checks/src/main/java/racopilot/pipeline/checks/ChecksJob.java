package racopilot.pipeline.checks;

import java.util.List;
import org.apache.flink.api.common.eventtime.Watermark;
import org.apache.flink.api.common.eventtime.WatermarkGenerator;
import org.apache.flink.api.common.eventtime.WatermarkOutput;
import org.apache.flink.api.common.eventtime.WatermarkStrategy;
import org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer;
import org.apache.flink.streaming.api.datastream.DataStream;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.EnvFactory;
import racopilot.pipeline.common.KafkaIo;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.Topics;

/**
 * checks ジョブのエントリポイント。マスク済みの側で動かす。マスクの鍵も参照表も読まない。
 * 環境変数: KAFKA_BOOTSTRAP, PIPELINE_PARALLELISM, CHECKPOINT_DIR, CHECKPOINT_INTERVAL_MS, STATE_BACKEND,
 * CHECKS_RETENTION_HOURS ほか(ChecksSettings)。
 */
public final class ChecksJob {
    private ChecksJob() {}

    public static final String NAME = "ra-checks";
    /** eval.label は読まない。 */
    public static final List<String> INPUT_TOPICS = List.of(Topics.RA_USAGE, Topics.RA_RECHARGE, Topics.RA_FILE,
            Topics.RA_LOG, Topics.RA_SETTLEMENT, Topics.RA_REJECT, Topics.RA_TARIFF, Topics.RA_RERATE);

    public static void main(String[] args) throws Exception {
        ChecksSettings settings = ChecksSettings.fromEnv(System.getenv());
        StreamExecutionEnvironment env = EnvFactory.cluster(settings, NAME);
        define(env, settings);
        env.execute(NAME);
    }

    /** 加入者ごとの検査に入るトピック。状態を消す基準(入力の進み具合)は、この2つのパーティションだけで決める。 */
    public static final List<String> SUBSCRIBER_TOPICS = List.of(Topics.RA_USAGE, Topics.RA_RECHARGE);
    public static final List<String> OTHER_TOPICS =
            List.of(Topics.RA_FILE, Topics.RA_LOG, Topics.RA_SETTLEMENT, Topics.RA_REJECT, Topics.RA_RERATE);

    /**
     * 加入者のトピックの進み具合(ウォーターマーク)。時刻は Kafka が記録に付けた時刻(届いた時刻)で、パーティションごとに
     * 単調に増える。全パーティションのうち最も遅れているものが全体の進み具合になる。
     * 状態の掃除の基準と、残高のつながりの判定の時機(チャージより前に届いた記録を読み終えたか)に使う。
     * ほかの検知はこれを待たない。
     *
     * <p>「しばらく記録が無いパーティションを計算から外す」仕組み(idleness)は使わない。実時間で外すと、
     * まとめ読みの途中で1つのパーティションの読み取りが止まったときに、ほかが進んだ分だけ進み具合が跳び、
     * 止まっていたパーティションの記録が届く前に状態を消してしまう。
     * そのかわり、記録が1件も来ないパーティションがあると進み具合は止まり、掃除と残高のつながりの判定が止まる
     * (進み具合が動き出せばまとめて判定する。状態は実時間の TTL で消える)。
     */
    public static WatermarkStrategy<KafkaMsg> arrivalProgress() {
        return WatermarkStrategy.<KafkaMsg>forMonotonousTimestamps();
    }

    /** 進み具合を縛らない入力(ファイル、ログ、精算、退けた行、料金表)。静かでも、加入者の状態の掃除を止めない。 */
    public static WatermarkStrategy<KafkaMsg> unconstrained() {
        return WatermarkStrategy.forGenerator(ctx -> new Unconstrained());
    }

    /** 常に「十分に進んでいる」と知らせる。 */
    public static class Unconstrained implements WatermarkGenerator<KafkaMsg> {
        @Override
        public void onEvent(KafkaMsg event, long eventTimestamp, WatermarkOutput output) {}

        @Override
        public void onPeriodicEmit(WatermarkOutput output) {
            output.emitWatermark(new Watermark(Long.MAX_VALUE - 1));
        }
    }

    /**
     * 状態なしで始めるときの読み始めの位置。既定は先頭(earliest)。
     *
     * <p>状態(料金表、再送の確認、残高の台帳、連番、アラームの足し込み)なしで途中から読むと、
     * 料金表が空なので全部が UNRATED_USAGE になり、アラームは 0 から数え直した件数で本来の値を上書きする。
     * 先頭から読めば、状態を作り直し、同じ finding_id / alarm_id で同じ結果を出し直す(下流は後の値が勝つ)。
     * CHECKS_START_FROM=committed を明示したときだけ、前回のグループの位置から読む(何が欠けるかは README)。
     * 料金表(ra.tariff)は、どちらのときも必ず先頭から読む。
     */
    public static OffsetsInitializer startOffsets(ChecksSettings settings) {
        return "committed".equals(settings.startFrom) ? KafkaIo.committed() : OffsetsInitializer.earliest();
    }

    public static OffsetsInitializer tariffOffsets() {
        return OffsetsInitializer.earliest();
    }

    /** Kafka の入力と出力をつないだジョブを env に定義する。読む側は read_committed。 */
    public static void define(StreamExecutionEnvironment env, ChecksSettings settings) {
        OffsetsInitializer start = startOffsets(settings);
        DataStream<KafkaMsg> subscribers = env
                .fromSource(KafkaIo.source(settings, settings.groupId, SUBSCRIBER_TOPICS, true, start),
                        arrivalProgress(), "ra-usage-recharge")
                .uid("checks-source-subscriber");
        DataStream<KafkaMsg> others = env
                .fromSource(KafkaIo.source(settings, settings.groupId, OTHER_TOPICS, true, start),
                        unconstrained(), "ra-file-log-settlement-reject")
                .uid("checks-source-other");
        DataStream<KafkaMsg> tariffs = env
                .fromSource(KafkaIo.source(settings, settings.groupId, List.of(Topics.RA_TARIFF), true, tariffOffsets()),
                        unconstrained(), "ra-tariff")
                .uid("checks-source-tariff");
        ChecksTopology.build(subscribers.union(others, tariffs), settings, Clock.SYSTEM)
                .sinkTo(KafkaIo.sink(settings, settings.transactionalIdPrefix))
                .uid("checks-sink").name("finding-alarm");
    }
}
