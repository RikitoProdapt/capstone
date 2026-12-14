package racopilot.pipeline.checks;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import org.apache.flink.runtime.testutils.MiniClusterResourceConfiguration;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.test.junit5.MiniClusterExtension;
import org.apache.flink.util.CloseableIterator;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.RegisterExtension;
import org.junit.jupiter.api.io.TempDir;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.EnvFactory;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;

/**
 * checks の流れ全体を、実際の Flink(MiniCluster、並列度2、チェックポイントあり)で動かす。
 * すべての control が出ること、同じ入力を2回流しても結果が変わらないこと(再送で二重に数えない)を確かめる。
 */
class ChecksPipelineIT {
    @RegisterExtension
    static final MiniClusterExtension FLINK = new MiniClusterExtension(new MiniClusterResourceConfiguration.Builder()
            .setNumberTaskManagers(1).setNumberSlotsPerTaskManager(2).build());

    static final String NE2 = "NE_SECONDELEMENT";

    static String sub(int i) {
        return "98XX-CIRCLE07-SUB_S" + i;
    }

    static List<KafkaMsg> scenario() {
        List<KafkaMsg> in = new ArrayList<>();
        in.add(new KafkaMsg(Topics.RA_TARIFF, "T100", Fixtures.tariffJson("T100", "v1", "2026-01-01", "0.50"), null));
        // ファイル: 装置1は 1,2,4 のあと 3 が遅れて届く(解消)。装置2は 1,3(抜けたまま)。
        String[][] files = {{"f1.csv", Fixtures.NE, "1"}, {"f2.csv", Fixtures.NE, "2"}, {"f4.csv", Fixtures.NE, "4"},
                {"g1.csv", NE2, "1"}, {"g3.csv", NE2, "3"}, {"f3.csv", Fixtures.NE, "3"}};
        int minute = 0;
        for (String[] f : files) {
            in.add(new KafkaMsg(Topics.RA_FILE, f[0], Fixtures.fileJson(f[0], "usage.csv", f[1], Long.parseLong(f[2]),
                    "HEADER", null, null, "2026-12-11T10:" + String.format("%02d", minute++) + ":00Z"), null));
        }
        in.add(new KafkaMsg(Topics.RA_FILE, "f1.csv",
                Fixtures.fileJson("f1.csv", "usage.csv", Fixtures.NE, 1L, "TRAILER", 10L, 10L, "2026-12-11T10:01:30Z"), null));
        in.add(new KafkaMsg(Topics.RA_FILE, "f2.csv",
                Fixtures.fileJson("f2.csv", "usage.csv", Fixtures.NE, 2L, "TRAILER", 10L, 8L, "2026-12-11T10:02:30Z"), null));
        in.add(new KafkaMsg(Topics.RA_LOG, Fixtures.NE, Fixtures.logJson("2026-12-11T10:01:31Z", "f1.csv", 10, 10), null));
        in.add(new KafkaMsg(Topics.RA_LOG, Fixtures.NE, Fixtures.logJson("2026-12-11T10:02:31Z", "f2.csv", 10, 8), null));
        in.add(new KafkaMsg(Topics.RA_REJECT, "usage.csv", Fixtures.rejectJson("usage.csv", "f2.csv", 5L, "BAD_MSISDN"), null));
        // 利用
        in.add(usage(Fixtures.SUB, "U-OK", "voice", "local", "2026-12-11T10:00:00Z", "125", "1.50", "T100", null));
        in.add(usage(sub(1), "M1", "voice", "local", "2026-12-11T10:05:00Z", "60", "0.80", "T100", null));
        in.add(usage(sub(2), "M2", "voice", "local", "2026-12-11T10:15:00Z", "60", "0.80", "T100", null));
        in.add(usage(sub(3), "M3", "voice", "local", "2026-12-11T10:25:00Z", "60", "0.80", "T100", null));
        in.add(usage(sub(4), "UNR", "voice", "local", "2026-12-11T10:30:00Z", "60", null, "T100", null));
        in.add(usage(sub(4), "ZR", "data", "default", "2026-12-11T10:31:00Z", "1024", "0.00", "T100", null));
        in.add(usage(sub(5), "D1", "voice", "local", "2026-12-11T10:40:00Z", "60", "0.50", "T100", null));
        in.add(usage(sub(5), "D2", "voice", "local", "2026-12-11T10:40:00Z", "60", "0.50", "T100", null));
        in.add(usage(sub(6), "X999", "voice", "local", "2026-12-11T10:45:00Z", "60", "0.50", "T999", null));
        in.add(usage(sub(7), "RO1", "roaming", "roam-voice", "2026-12-11T08:00:00Z", "60", "5.00", "T100", "P01"));
        in.add(usage(sub(7), "RO2", "roaming", "roam-voice", "2026-12-11T09:00:00Z", "60", "5.00", "T100", "P01"));
        // チャージ: 計算が合わず、残高もつながらない
        in.add(new KafkaMsg(Topics.RA_RECHARGE, sub(8),
                Fixtures.rechargeJson(sub(8), "RC1", "2026-12-11T09:00:00Z", "100.00", "0.00", "100.00"), null));
        in.add(usage(sub(8), "B1", "voice", "local", "2026-12-11T09:30:00Z", "60", "0.50", "T100", null));
        in.add(new KafkaMsg(Topics.RA_RECHARGE, sub(8),
                Fixtures.rechargeJson(sub(8), "RC2", "2026-12-11T10:00:00Z", "50.00", "95.00", "150.00"), null));
        // 精算: 相手は3件 15.00、こちらは2件 10.00
        in.add(new KafkaMsg(Topics.RA_SETTLEMENT, "P01",
                Fixtures.settlementJson("P01", "2026-12-11", "roam-voice", 3, "15.00"), null));
        return in;
    }

    static KafkaMsg usage(String sub, String id, String service, String group, String start, String quantity,
            String rated, String tariff, String partner) {
        return new KafkaMsg(Topics.RA_USAGE, sub,
                Fixtures.usageJson(sub, id, service, group, start, quantity, rated, tariff, partner), null);
    }

    /** 流して、最後の状態を返す。finding は finding_id ごと、アラームは alarm_id ごとに、後の値が勝つ。 */
    static Result run(List<KafkaMsg> input, Path dir, String name) throws Exception {
        ChecksSettings settings = new ChecksSettings();
        settings.checkpointDir = dir.resolve(name).toString();
        settings.checkpointIntervalMs = 200;
        // RocksDB を読める環境では RocksDB で、読めない環境(この Windows など)では hashmap で動かす
        settings.stateBackend = EnvFactory.rocksDbAvailable() ? "rocksdb" : "hashmap";
        System.out.println("ChecksPipelineIT: state backend = " + settings.stateBackend);
        settings.parallelism = 2;
        org.apache.flink.configuration.Configuration conf = EnvFactory.configuration(settings, name);
        conf.setString("restart-strategy.type", "none");
        StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment(conf);
        env.setParallelism(2);
        Result r = new Result();
        try (CloseableIterator<OutRecord> it =
                ChecksTopology.build(env.fromData(input), settings, Clock.SYSTEM).executeAndCollect()) {
            while (it.hasNext()) {
                OutRecord o = it.next();
                JsonNode n = Json.parseOrNull(o.value);
                r.all.add(o);
                if (o.topic.equals(Topics.RA_FINDING)) {
                    r.findings.put(n.get("finding_id").asText(), n);
                } else {
                    assertEquals(Topics.RA_ALARM, o.topic);
                    r.alarms.put(n.get("alarm_id").asText(), n);
                }
            }
        }
        return r;
    }

    static final class Result {
        final List<OutRecord> all = new ArrayList<>();
        final Map<String, JsonNode> findings = new LinkedHashMap<>();
        final Map<String, JsonNode> alarms = new LinkedHashMap<>();

        /** 解消されていない finding。「control:ref_id」→ delta。 */
        Map<String, String> openFindings() {
            Map<String, String> m = new TreeMap<>();
            findings.values().stream().filter(n -> !n.get("detail").get("status").asText().equals("resolved"))
                    .forEach(n -> m.put(n.get("control").asText() + ":" + n.get("ref_id").asText(), n.get("delta").asText()));
            return m;
        }

        /** 件数が残っているアラーム。alarm_id → 「control 件数 取りすぎ 取り漏れ status」。 */
        Map<String, String> openAlarms() {
            Map<String, String> m = new TreeMap<>();
            alarms.forEach((id, n) -> {
                if (n.get("count").asLong() > 0) {
                    m.put(id, n.get("control").asText() + " " + n.get("count").asLong() + " " + n.get("amount_over").asText()
                            + " " + n.get("amount_under").asText() + " " + n.get("status").asText());
                }
            });
            return m;
        }

        Set<String> openAlarmSummaries() {
            return new TreeSet<>(openAlarms().values());
        }
    }

    @Test
    void everyControlFiresAndReplayDoesNotDoubleCount(@TempDir Path dir) throws Exception {
        Result once = run(scenario(), dir, "once");

        Map<String, String> expected = new TreeMap<>();
        expected.put("RATING_MISMATCH:M1", "0.30");
        expected.put("RATING_MISMATCH:M2", "0.30");
        expected.put("RATING_MISMATCH:M3", "0.30");
        expected.put("UNRATED_USAGE:UNR", "-0.50");
        expected.put("INVALID_ZERO_RATING:ZR", "-1.00");
        expected.put("DUPLICATE_CHARGE:D2", "0.50");
        expected.put("UNRATED_USAGE:X999", "null");
        expected.put("RECHARGE_ARITHMETIC:RC2", "-5.00");
        expected.put("BALANCE_CONTINUITY:RC2", "4.50");
        expected.put("FILE_SEQUENCE_GAP:g3.csv", "null");
        expected.put("FILE_COUNT_MISMATCH:f2.csv", "null");
        expected.put("MEDIATION_IN_OUT_DIFF:f2.csv", "null");
        expected.put("PARSE_REJECT:f2.csv:5", "null");
        expected.put("SETTLEMENT_MISMATCH:P01|2026-12-11|roaming|roam-voice", "-5.00");
        assertEquals(expected, once.openFindings());

        // 抜けていたファイルが届いた装置1の連番のアラームは cleared
        JsonNode cleared = once.alarms.values().stream()
                .filter(n -> n.get("control").asText().equals("FILE_SEQUENCE_GAP")
                        && n.get("dims").get("ne_token").asText().equals(Fixtures.NE))
                .findFirst().orElseThrow();
        assertEquals("cleared", cleared.get("status").asText());
        assertEquals(0, cleared.get("count").asLong());

        assertEquals(new TreeSet<>(List.of(
                "RATING_MISMATCH 3 0.90 0.00 open",
                "UNRATED_USAGE 1 0.00 0.50 open",
                "UNRATED_USAGE 1 0.00 0.00 open",
                "INVALID_ZERO_RATING 1 0.00 1.00 open",
                "DUPLICATE_CHARGE 1 0.50 0.00 open",
                "RECHARGE_ARITHMETIC 1 0.00 5.00 open",
                "BALANCE_CONTINUITY 1 4.50 0.00 open",
                "FILE_SEQUENCE_GAP 1 0.00 0.00 open",
                "FILE_COUNT_MISMATCH 1 0.00 0.00 open",
                "MEDIATION_IN_OUT_DIFF 1 0.00 0.00 open",
                "PARSE_REJECT 1 0.00 0.00 open",
                "SETTLEMENT_MISMATCH 1 0.00 5.00 open")), once.openAlarmSummaries());
        assertEquals(12, once.openAlarms().size());
        JsonNode rating = once.alarms.values().stream()
                .filter(n -> n.get("control").asText().equals("RATING_MISMATCH")).findFirst().orElseThrow();
        assertEquals(3, rating.get("subscribers").asLong());
        assertEquals("2026-12-11T10:00:00Z", rating.get("bucket_start").asText());

        // 出力はマスク済みの値と ID だけ。評価用のラベルは出てこない。
        for (OutRecord o : once.all) {
            assertFalse(o.value.contains("gt_incident_id"));
        }

        // 同じ入力を続けて2回流す。再送は捨てられ、finding もアラームの件数も変わらない。
        List<KafkaMsg> twice = new ArrayList<>(scenario());
        twice.addAll(scenario());
        Result replayed = run(twice, dir, "twice");
        assertEquals(once.openFindings(), replayed.openFindings());
        assertEquals(once.openAlarms(), replayed.openAlarms());
    }

    @Test
    void unreadableMaskedRecordBecomesParseReject(@TempDir Path dir) throws Exception {
        List<KafkaMsg> in = List.of(
                new KafkaMsg(Topics.RA_USAGE, "k", "{\"record_id\":\"R1\"", null).at(3, 42L),
                new KafkaMsg(Topics.RA_TARIFF, "T1", "{\"tariff_id\":\"T1\"}", null).at(0, 7L),
                new KafkaMsg(Topics.RA_TARIFF, "T1", null, null).at(0, 8L));
        Result r = run(in, dir, "unreadable");
        assertEquals(Map.of("PARSE_REJECT:ra.usage:3:42", "null", "PARSE_REJECT:ra.tariff:0:7", "null"), r.openFindings());
        assertTrue(r.findings.values().stream()
                .allMatch(n -> n.get("detail").get("reason").asText().equals("MALFORMED_RA_RECORD")));
    }
}
