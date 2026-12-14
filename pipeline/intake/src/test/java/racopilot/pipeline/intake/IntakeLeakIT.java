package racopilot.pipeline.intake;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.runtime.testutils.MiniClusterResourceConfiguration;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.test.junit5.MiniClusterExtension;
import org.apache.flink.util.CloseableIterator;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.RegisterExtension;
import org.junit.jupiter.api.io.TempDir;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.EnvFactory;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;

/**
 * 漏れの試験。平文の値が分かっている入力を、実際の Flink(MiniCluster)の intake に通し、
 * どの出力(キーと値)にも、テスト中のログにも、平文が現れないことを確かめる。
 */
class IntakeLeakIT {
    @RegisterExtension
    static final MiniClusterExtension FLINK = new MiniClusterExtension(new MiniClusterResourceConfiguration.Builder()
            .setNumberTaskManagers(1).setNumberSlotsPerTaskManager(2).build());

    static final String[] MSISDNS = {"9820012345", "9820054321", "7011122233"};
    static final String IMSI = "404200123456789";
    static final String IMEI = "352099001761481";
    static final String CELL = "MH-MUM-04512";
    static final String HOST2 = "chg-07.del.opnet.example";
    static final String[] SECRETS = {"AKx9Zq7Lm2Pp0sR4tUv6", "S3cr3t!Pass", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.sig-part",
            "sk_live_51Hxyz", "st-tok-778899"};
    static final String EMAIL = "ravi.kumar@mail.example";
    static final String AADHAAR = "2345 6789 0123";
    static final String PAN = "ABCDE1234F";

    @Test
    void noClearValueReachesAnyOutput(@TempDir Path dir) throws Exception {
        IntakeSettings settings = TestData.settings(dir);
        settings.checkpointDir = dir.resolve("chk").toString();
        settings.stateBackend = "rocksdb";
        settings.parallelism = 2;

        List<KafkaMsg> in = new ArrayList<>();
        long line = 0;
        // CSV のファイル。正しい行、壊れた行、欄がずれた行。
        in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE, TestData.csvHeader(TestData.CSV_FILE, 123), ++line));
        for (int i = 0; i < 30; i++) {
            String msisdn = (i % 3 == 0 ? "+91" : i % 3 == 1 ? "0" : "") + MSISDNS[i % 3];
            in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE,
                    TestData.csv("R-C-" + i, msisdn, "1.50", i % 5 == 0 ? "INC-1" : ""), ++line));
        }
        in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE, "R-BAD," + MSISDNS[0] + "," + IMSI + "," + IMEI, ++line));
        in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE, TestData.csv(MSISDNS[1], MSISDNS[1], "1.00", ""), ++line));
        in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE,
                TestData.csv("R-SHIFT", MSISDNS[0], "1.00", "").replace(",T100,", ",0" + MSISDNS[1] + ","), ++line));
        in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE,
                TestData.csv("R-SHIFT2", MSISDNS[0], "1.00", "").replace(",default,", "," + CELL + ","), ++line));
        in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE, "#TRL," + TestData.CSV_FILE + ",34", ++line));
        // 固定長のファイル
        line = 0;
        in.add(new KafkaMsg(Topics.OP_USAGE_FW, TestData.FW_FILE, TestData.fwHeader(TestData.FW_FILE, HOST2, 7), ++line));
        for (int i = 0; i < 10; i++) {
            in.add(new KafkaMsg(Topics.OP_USAGE_FW, TestData.FW_FILE,
                    TestData.fw("R-F-" + i, "+91" + MSISDNS[i % 3], "roaming", "61", "12.50", "roam-voice", "P01", ""), ++line));
        }
        in.add(new KafkaMsg(Topics.OP_USAGE_FW, TestData.FW_FILE, "D" + MSISDNS[0] + " " + IMSI + " truncated", ++line));
        in.add(new KafkaMsg(Topics.OP_USAGE_FW, TestData.FW_FILE, TestData.fwTrailer(TestData.FW_FILE, 11), ++line));
        // チャージ
        for (int i = 0; i < 6; i++) {
            in.add(new KafkaMsg(Topics.OP_RECHARGE, MSISDNS[i % 3], "{\"recharge_id\":\"RC-" + i + "\",\"msisdn\":\"91"
                    + MSISDNS[i % 3] + "\",\"channel\":\"retail\",\"amount\":50,\"balance_before\":1.00,"
                    + "\"balance_after\":51.00,\"timestamp\":\"2026-12-11T09:00:00Z\"}", null));
        }
        in.add(new KafkaMsg(Topics.OP_RECHARGE, MSISDNS[0], "{\"msisdn\":\"" + MSISDNS[0] + "\", broken", null));
        // ログ。秘密と個人の情報を混ぜる。
        in.add(new KafkaMsg(Topics.OP_LOG, TestData.HOST, "2026-12-11T10:00:01Z host=" + TestData.HOST
                + " ip=10.12.3.4 level=INFO comp=mediation event=FILE_CLOSE file=" + TestData.CSV_FILE
                + " seq=123 records_in=34 records_out=34 msg=\"closed " + TestData.CSV_FILE + "\"", null));
        in.add(new KafkaMsg(Topics.OP_LOG, HOST2, "2026-12-11T10:00:02Z host=" + HOST2
                + " ip=192.168.44.17 level=ERROR comp=charging event=RATING_ERROR record=R-C-3 reason=timeout"
                + " api_key=" + SECRETS[0] + " password=" + SECRETS[1] + " secret=" + SECRETS[3] + " token=" + SECRETS[4]
                + " upstream=" + TestData.HOST + " msisdn=" + MSISDNS[2] + " imsi=" + IMSI + " cell=" + CELL
                + " msg=\"rating failed for " + MSISDNS[0] + " (imsi " + IMSI + ") via " + HOST2.toUpperCase()
                + " 192.168.44.17 -> 10.12.3.99; request headers: Authorization: Bearer " + SECRETS[2]
                + " contact " + EMAIL + " id " + AADHAAR + " pan " + PAN + " password: " + SECRETS[1] + "\"", null));
        in.add(new KafkaMsg(Topics.OP_LOG, HOST2, "garbage " + MSISDNS[0] + " " + HOST2 + " password=" + SECRETS[1], null));
        in.add(new KafkaMsg(Topics.OP_LOG, HOST2, "2026-12-11T10:00:03Z host=" + HOST2 + " ip=192.168.44.17 level=INFO"
                + " comp=charging event=PARTNER_SYNC partner=P01 status=ok Authorization: Bearer " + SECRETS[2]
                + " msg=\"sync ok\"", null));
        // 通す欄に入った識別子、前置きの付いた秘密、本文のセル ID、くっついた数字、属性の名前
        in.add(new KafkaMsg(Topics.OP_LOG, HOST2, "2026-12-11T10:00:04Z host=" + HOST2 + " ip=192.168.44.17 level=WARN"
                + " comp=charging event=RATING_ERROR record=" + MSISDNS[1] + " file=" + TestData.HOST + " msg=\"\"", null));
        in.add(new KafkaMsg(Topics.OP_LOG, HOST2, "2026-12-11T10:00:05Z host=" + HOST2 + " ip=192.168.44.17 level=WARN"
                + " comp=charging event=HANDOVER target_cell=" + CELL + " client_secret=" + SECRETS[3] + " msisdn_"
                + MSISDNS[2] + "=1 msg=\"handover to " + CELL + " failed for msisdn_" + MSISDNS[0] + "x; access_token: "
                + SECRETS[4] + " db_password=" + SECRETS[1] + " Authorization: Basic " + SECRETS[2] + "\"", null));
        in.add(new KafkaMsg(Topics.OP_USAGE_CSV, TestData.CSV_FILE, TestData.csv(MSISDNS[2], MSISDNS[0], "1.00", "INC-1"), 40L));
        // 精算
        in.add(new KafkaMsg(Topics.OP_SETTLEMENT, "P01", "#HDR,STL_P01_20261211.csv,P01,2026-12-11", 1L));
        in.add(new KafkaMsg(Topics.OP_SETTLEMENT, "P01", "P01,2026-12-11,roaming,roam-voice,10,125.00", 2L));
        in.add(new KafkaMsg(Topics.OP_SETTLEMENT, "P01", "P01,2026-12-11,roaming," + MSISDNS[0] + ",10,125.00", 3L));
        in.add(new KafkaMsg(Topics.OP_SETTLEMENT, "P01", "#TRL,STL_P01_20261211.csv,2", 4L));

        Configuration conf = EnvFactory.configuration(settings, "intake-leak-test");
        conf.setString("restart-strategy.type", "none");
        StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment(conf);
        env.setParallelism(2);
        List<OutRecord> out = new ArrayList<>();
        try (CloseableIterator<OutRecord> it =
                IntakeTopology.build(env.fromData(in), settings, Clock.SYSTEM).executeAndCollect()) {
            it.forEachRemaining(out::add);
        }

        Map<String, Long> perTopic = out.stream().collect(Collectors.groupingBy(r -> r.topic, Collectors.counting()));
        assertEquals(40L, perTopic.get(Topics.RA_USAGE));
        assertEquals(6L, perTopic.get(Topics.EVAL_LABEL), "INC-1 の付いた行は6件");
        assertEquals(6L, perTopic.get(Topics.RA_RECHARGE));
        assertEquals(5L, perTopic.get(Topics.RA_LOG));
        assertEquals(1L, perTopic.get(Topics.RA_SETTLEMENT));
        assertEquals(6L, perTopic.get(Topics.RA_FILE));
        // CSV 4件(欄の数、record_id に入った電話番号、tariff_id、rating_group)、固定長1、チャージ1、ログ1、精算1
        assertEquals(9L, perTopic.get(Topics.RA_REJECT));

        List<String> clear = new ArrayList<>(List.of(MSISDNS));
        clear.addAll(List.of(IMSI, IMEI, CELL, "opnet.example", "med-gw-01.blr", "chg-07.del", "10.12.3.4", "10.12.3.99",
                "192.168.44.17", EMAIL, "2345 6789", "234567890123", PAN, "19.0760", "72.8777", TestData.KEY));
        clear.addAll(List.of(SECRETS));
        for (OutRecord r : out) {
            String all = ((r.key == null ? "" : r.key) + "\u0000" + r.value).toLowerCase();
            for (String c : clear) {
                assertFalse(all.contains(c.toLowerCase()), () -> "平文が出力にある: トピック " + r.topic);
            }
            if (!Topics.EVAL_LABEL.equals(r.topic)) {
                assertFalse(r.value.contains("gt_incident_id") || r.value.contains("INC-1"), "ラベルが ra.* に出ている");
            }
        }
        // ファイルの中の順序が保たれ、文脈が付いていること
        assertTrue(out.stream().filter(r -> r.topic.equals(Topics.RA_USAGE))
                .allMatch(r -> r.value.contains("\"ne_token\":\"NE_") && r.value.contains("\"file_seq\":")));
        assertTrue(out.stream().anyMatch(r -> r.topic.equals(Topics.RA_FILE)
                && r.value.contains("\"kind\":\"TRAILER\",\"declared_count\":34,\"arrived_count\":34")));
        assertTrue(out.stream().anyMatch(r -> r.topic.equals(Topics.RA_FILE)
                && r.value.contains("\"kind\":\"TRAILER\",\"declared_count\":11,\"arrived_count\":11")));

        // ログにも平文が無いこと
        Path log = Path.of("target/test-logs/test.log");
        assertTrue(Files.exists(log), "テスト用のログのファイルが無い(log4j2-test.properties が効いていない)");
        String text = Files.readString(log).toLowerCase();
        assertTrue(text.contains("参照表を読んだ"), "ログに何も書かれていない");
        for (String c : clear) {
            assertFalse(text.contains(c.toLowerCase()), "平文がログにある");
        }
    }
}
