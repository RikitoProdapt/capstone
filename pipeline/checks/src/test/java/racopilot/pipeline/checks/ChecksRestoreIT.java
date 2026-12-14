package racopilot.pipeline.checks;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.apache.flink.api.common.eventtime.WatermarkStrategy;
import org.apache.flink.api.common.functions.MapFunction;
import org.apache.flink.api.common.typeinfo.TypeInformation;
import org.apache.flink.api.connector.source.lib.NumberSequenceSource;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.core.execution.JobClient;
import org.apache.flink.core.execution.SavepointFormatType;
import org.apache.flink.runtime.testutils.MiniClusterResourceConfiguration;
import org.apache.flink.streaming.api.datastream.DataStream;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.streaming.api.functions.sink.v2.DiscardingSink;
import org.apache.flink.test.junit5.MiniClusterExtension;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.RegisterExtension;
import org.junit.jupiter.api.io.TempDir;
import racopilot.pipeline.checks.ChecksPipelineIT.Result;
import racopilot.pipeline.common.EnvFactory;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;

/**
 * ジョブを途中で止めて、状態から再開する。
 * 入力の途中でセーブポイントを取って止め、同じジョブをそのセーブポイントから始めて残りを流す。
 * 止めずに最後まで流したときと、finding もアラームも同じになることを確かめる。
 * 状態バックエンドは hashmap(この PC では RocksDB を読み込めない。RocksDB での再開は確かめていない)。
 */
class ChecksRestoreIT {
    @RegisterExtension
    static final MiniClusterExtension FLINK = new MiniClusterExtension(new MiniClusterResourceConfiguration.Builder()
            .setNumberTaskManagers(1).setNumberSlotsPerTaskManager(2).build());

    static final List<KafkaMsg> INPUT = input();
    /** ここまで流したら止める。重複の片方(D1)、アラームに数えた3件、チャージの前、精算の行の前。 */
    static final int CUT = 19;

    static final ConcurrentLinkedQueue<OutRecord> OUT = new ConcurrentLinkedQueue<>();
    static final AtomicInteger READ = new AtomicInteger();
    static volatile boolean slowAfterCut;

    static List<KafkaMsg> input() {
        List<KafkaMsg> in = new ArrayList<>(ChecksPipelineIT.scenario());
        // 止める前の状態が要るもの: 同じアラームへの4件目、止める前に届いた記録の再送
        in.add(ChecksPipelineIT.usage(ChecksPipelineIT.sub(9), "M4", "voice", "local", "2026-12-11T10:35:00Z", "60",
                "0.80", "T100", null));
        in.add(ChecksPipelineIT.usage(ChecksPipelineIT.sub(1), "M1", "voice", "local", "2026-12-11T10:05:00Z", "60",
                "0.80", "T100", null));
        return in;
    }

    /** 番号を記録に変える。入力と同じタスクで動くので、ここで待てば入力も待つ。 */
    static class ToRecord implements MapFunction<Long, KafkaMsg> {
        private static final long serialVersionUID = 1L;

        @Override
        public KafkaMsg map(Long i) throws Exception {
            if (slowAfterCut && i >= CUT) {
                Thread.sleep(400);
            }
            READ.incrementAndGet();
            return INPUT.get(i.intValue());
        }
    }

    static class Collect implements MapFunction<OutRecord, OutRecord> {
        private static final long serialVersionUID = 1L;

        @Override
        public OutRecord map(OutRecord r) {
            OUT.add(r);
            return r;
        }
    }

    static StreamExecutionEnvironment job(Path dir, String name, String restoreFrom) {
        ChecksSettings settings = new ChecksSettings();
        settings.checkpointDir = dir.resolve(name).toString();
        settings.checkpointIntervalMs = 200;
        settings.stateBackend = "hashmap";
        settings.parallelism = 2;
        Configuration conf = EnvFactory.configuration(settings, name);
        conf.setString("restart-strategy.type", "none");
        if (restoreFrom != null) {
            conf.setString("execution.state-recovery.path", restoreFrom);
        }
        StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment(conf);
        env.setParallelism(2);
        DataStream<KafkaMsg> in = env
                .fromSource(new NumberSequenceSource(0, INPUT.size() - 1), WatermarkStrategy.noWatermarks(), "numbers")
                .uid("test-numbers").setParallelism(1)
                .map(new ToRecord()).returns(TypeInformation.of(KafkaMsg.class)).uid("test-records").setParallelism(1);
        ChecksTopology.build(in, settings, () -> Fixtures.NOW)
                .map(new Collect()).returns(TypeInformation.of(OutRecord.class)).uid("test-collect")
                .sinkTo(new DiscardingSink<>()).uid("test-sink");
        return env;
    }

    static Result result() {
        Result r = new Result();
        for (OutRecord o : OUT) {
            JsonNode n = Json.parseOrNull(o.value);
            r.all.add(o);
            if (o.topic.equals(Topics.RA_FINDING)) {
                r.findings.put(n.get("finding_id").asText(), n);
            } else {
                r.alarms.put(n.get("alarm_id").asText(), n);
            }
        }
        return r;
    }

    @Test
    void stopWithSavepointAndRestoreGivesTheSameResultAsAnUninterruptedRun(@TempDir Path dir) throws Exception {
        // 1. 止めずに最後まで
        OUT.clear();
        READ.set(0);
        slowAfterCut = false;
        job(dir, "whole", null).execute("whole");
        assertEquals(INPUT.size(), READ.get());
        Result whole = result();
        assertTrue(whole.openFindings().containsKey("DUPLICATE_CHARGE:D2"));

        // 2. 途中まで流し、セーブポイントを取って止める
        OUT.clear();
        READ.set(0);
        slowAfterCut = true;
        JobClient first = job(dir, "first", null).executeAsync("first");
        long deadline = System.currentTimeMillis() + 60_000;
        while (READ.get() < CUT && System.currentTimeMillis() < deadline) {
            Thread.sleep(10);
        }
        assertTrue(READ.get() >= CUT, "止める位置まで進まなかった");
        String savepoint = null;
        for (int attempt = 0; savepoint == null; attempt++) {
            try {
                savepoint = first.stopWithSavepoint(false, dir.resolve("savepoints").toUri().toString(),
                        SavepointFormatType.CANONICAL).get(60, TimeUnit.SECONDS);
            } catch (java.util.concurrent.ExecutionException e) {
                // 起動した直後で、まだ全部のタスクが動いていないと断られる。少し待ってやり直す。
                if (attempt >= 20) {
                    throw e;
                }
                Thread.sleep(100);
            }
        }
        int readBefore = READ.get();
        int outBefore = OUT.size();
        assertTrue(readBefore < INPUT.size(), "止める前に全部流れてしまった(再開の検査にならない): " + readBefore);
        assertTrue(outBefore > 0);

        // 3. セーブポイントから始めて、残りを流す
        slowAfterCut = false;
        job(dir, "second", savepoint).execute("second");
        assertEquals(INPUT.size(), READ.get(), "再開後は、止めた位置の続きだけを読む(先頭から読み直さない)");
        assertTrue(OUT.size() > outBefore);
        Result resumed = result();

        assertEquals(whole.openFindings(), resumed.openFindings());
        assertEquals(whole.openAlarms(), resumed.openAlarms());
        // 状態が引き継がれた証拠: 止める前の3件と止めた後の1件が同じアラームに入り、再送の M1 は数えない
        assertTrue(resumed.openAlarmSummaries().contains("RATING_MISMATCH 4 1.20 0.00 open"),
                resumed.openAlarmSummaries().toString());
    }
}
