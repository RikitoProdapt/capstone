package racopilot.pipeline.intake;

import java.io.IOException;
import java.nio.file.Paths;
import java.time.Duration;
import org.apache.flink.api.common.functions.OpenContext;
import org.apache.flink.api.common.functions.RichFlatMapFunction;
import org.apache.flink.api.common.state.StateTtlConfig;
import org.apache.flink.api.common.state.ValueState;
import org.apache.flink.api.common.state.ValueStateDescriptor;
import org.apache.flink.metrics.Counter;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;
import racopilot.pipeline.masking.Masker;
import racopilot.pipeline.masking.RefTables;

/** IntakeProcessor を Flink の演算子として動かす。ログには件数と理由のコードしか出さない。 */
public final class IntakeFunctions {
    private IntakeFunctions() {}

    private static final Logger LOG = LoggerFactory.getLogger(IntakeFunctions.class);

    /**
     * 鍵と参照表は、処理役が起動するときにファイルから読む(ジョブの定義には入れない)。
     *
     * <p>番号帯とセルの参照表が無ければ、取り込みを始めない(例外で落とし、Flink の起こし直しに任せる)。
     * 無いまま始めると、全員の地域が「不明」(CIRCLE00)のトークンになり、加入者台帳・保管庫・正解の表(どれも地域つき)と
     * 同じ加入者が別のトークンになる(補償が全員「台帳に無い」で止まる)。受け側を先に起こし、参照表を後から置く作り直しの
     * 順番(ci/stack_up.sh、deploy/azure/rebuild.sh)でも、参照表が置かれた後の起こし直しで正しく始まる。
     */
    static IntakeProcessor load(IntakeSettings s) throws IOException {
        byte[] key = Masker.readKey(Paths.get(s.maskKeyFile));
        RefTables ref = RefTables.load(Paths.get(s.refDir));
        if (ref.seriesSize() == 0 || ref.cellsSize() == 0) {
            throw new IOException("参照表が無い(" + s.refDir + " の number_series.csv と cells.csv)。取り込みを始めない");
        }
        LOG.info("参照表を読んだ: 番号帯 {} 件, セル {} 件", ref.seriesSize(), ref.cellsSize());
        return new IntakeProcessor(new Masker(key, ref), s.maxClockAheadSeconds * 1000L);
    }

    private static void emit(Iterable<OutRecord> records, Collector<OutRecord> out, Counter rejects) {
        for (OutRecord r : records) {
            if (Topics.RA_REJECT.equals(r.topic)) {
                rejects.inc();
            }
            out.collect(r);
        }
    }

    /** ファイルの文脈が要る入力(利用、精算)。キーは「トピック + Kafka のキー」。 */
    public static class FileScoped extends KeyedProcessFunction<String, KafkaMsg, OutRecord> {
        private static final long serialVersionUID = 1L;
        private final IntakeSettings settings;
        private final Clock clock;
        private transient IntakeProcessor processor;
        private transient ValueState<FileCtx> ctxState;
        private transient Counter rejects;
        private transient FileCtxStore store;

        public FileScoped(IntakeSettings settings, Clock clock) {
            this.settings = settings;
            this.clock = clock;
        }

        @Override
        public void open(OpenContext openContext) throws Exception {
            processor = load(settings);
            ValueStateDescriptor<FileCtx> d = new ValueStateDescriptor<>("file-ctx", FileCtx.class);
            // 末尾行が来ないファイルの文脈が残り続けないようにする。判定には使わない。
            d.enableTimeToLive(StateTtlConfig.newBuilder(Duration.ofHours(settings.fileContextTtlHours)).build());
            ctxState = getRuntimeContext().getState(d);
            rejects = getRuntimeContext().getMetricGroup().counter("rejects");
            store = new FileCtxStore() {
                @Override
                public FileCtx get() throws Exception {
                    return ctxState.value();
                }

                @Override
                public void put(FileCtx ctx) throws Exception {
                    ctxState.update(ctx);
                }

                @Override
                public void clear() {
                    ctxState.clear();
                }
            };
        }

        @Override
        public void processElement(KafkaMsg m, Context ctx, Collector<OutRecord> out) {
            emit(processor.process(m.topic, m.key, m.lineNo, m.value, store, clock.nowMs(), m.landedMs), out, rejects);
        }
    }

    /** 状態の要らない入力(チャージ、ログ)。 */
    public static class Stateless extends RichFlatMapFunction<KafkaMsg, OutRecord> {
        private static final long serialVersionUID = 1L;
        private final IntakeSettings settings;
        private final Clock clock;
        private transient IntakeProcessor processor;
        private transient Counter rejects;

        public Stateless(IntakeSettings settings, Clock clock) {
            this.settings = settings;
            this.clock = clock;
        }

        @Override
        public void open(OpenContext openContext) throws Exception {
            processor = load(settings);
            rejects = getRuntimeContext().getMetricGroup().counter("rejects");
        }

        @Override
        public void flatMap(KafkaMsg m, Collector<OutRecord> out) {
            emit(processor.process(m.topic, m.key, m.lineNo, m.value, FileCtxStore.NONE, clock.nowMs(), m.landedMs), out, rejects);
        }
    }
}
