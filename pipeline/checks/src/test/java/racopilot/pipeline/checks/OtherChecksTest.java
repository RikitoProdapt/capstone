package racopilot.pipeline.checks;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static racopilot.pipeline.checks.Fixtures.bd;
import static racopilot.pipeline.checks.Fixtures.controls;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.ArrayList;
import java.util.List;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.api.java.functions.KeySelector;
import org.apache.flink.runtime.checkpoint.OperatorSubtaskState;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.streaming.api.operators.KeyedProcessOperator;
import org.apache.flink.streaming.util.KeyedOneInputStreamOperatorTestHarness;
import org.junit.jupiter.api.Test;
import racopilot.pipeline.checks.Model.FileEvent;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.LogEvent;
import racopilot.pipeline.checks.Model.Reject;
import racopilot.pipeline.checks.Model.SettleEvent;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.OutRecord;

/** ファイル、ログ、退けた行、精算、アラームの足し込み。Flink の演算子を harness で動かす。 */
class OtherChecksTest {

    static <I, O> KeyedOneInputStreamOperatorTestHarness<String, I, O> harness(KeyedProcessFunction<String, I, O> fn,
            KeySelector<I, String> key) throws Exception {
        KeyedOneInputStreamOperatorTestHarness<String, I, O> h =
                new KeyedOneInputStreamOperatorTestHarness<>(new KeyedProcessOperator<>(fn), key, Types.STRING);
        h.open();
        return h;
    }

    static FileEvent header(String file, long seq, String arrivedAt) {
        return Records.file(Fixtures.fileJson(file, "usage.csv", Fixtures.NE, seq, "HEADER", null, null, arrivedAt));
    }

    static FileEvent trailer(String file, long seq, long declared, long arrived) {
        return Records.file(Fixtures.fileJson(file, "usage.csv", Fixtures.NE, seq, "TRAILER", declared, arrived,
                "2026-12-11T10:05:00Z"));
    }

    // --- FILE_SEQUENCE_GAP ---

    @Test
    void sequenceGapOpensAndClearsWhenMissingFilesArrive() throws Exception {
        var h = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
        h.processElement(header("f1.csv", 1, "2026-12-11T10:00:00Z"), 0);
        h.processElement(header("f2.csv", 2, "2026-12-11T10:05:00Z"), 0);
        assertEquals(List.of(), h.extractOutputValues(), "連番どおりなら何も出ない");

        h.processElement(header("f5.csv", 5, "2026-12-11T10:20:00Z"), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("FILE_SEQUENCE_GAP:open"), controls(out));
        Finding gap = out.get(0).finding;
        assertEquals("file", gap.refType);
        assertEquals("f5.csv", gap.refId);
        assertEquals(bd("3"), gap.expected);
        assertEquals(bd("5"), gap.actual);
        assertNull(gap.delta);
        assertEquals("2", gap.detail.get("missing_count"));
        assertEquals(Fixtures.NE, gap.neToken);

        // 同じ HEADER の再送は無視する
        h.processElement(header("f5.csv", 5, "2026-12-11T10:21:00Z"), 0);
        assertEquals(1, h.extractOutputValues().size());

        // 抜けていた 3 が届く: 訂正(残りは 4)。4 も届く: 解消。
        h.processElement(header("f3.csv", 3, "2026-12-11T10:30:00Z"), 0);
        h.processElement(header("f4.csv", 4, "2026-12-11T10:31:00Z"), 0);
        out = h.extractOutputValues();
        assertEquals(List.of("FILE_SEQUENCE_GAP:open", "FILE_SEQUENCE_GAP:revised", "FILE_SEQUENCE_GAP:resolved"),
                controls(out));
        assertEquals("1", out.get(1).finding.detail.get("missing_count"));
        assertEquals("4", out.get(1).finding.detail.get("missing_from"));
        assertEquals(-1, out.get(2).countDelta);
        assertEquals(out.get(0).alarmId, out.get(2).alarmId, "最初と同じアラームを消す");
        assertEquals(out.get(0).finding.findingId, out.get(2).finding.findingId);

        // 続きは正常
        h.processElement(header("f6.csv", 6, "2026-12-11T10:40:00Z"), 0);
        assertEquals(3, h.extractOutputValues().size());
        h.close();
    }

    /** 最後に開いている FILE_SEQUENCE_GAP を「対象のファイル: 抜けの範囲」で返す。 */
    static List<String> openGaps(List<FindingUpdate> out) {
        java.util.Map<String, String> last = new java.util.TreeMap<>();
        for (FindingUpdate u : out) {
            Finding f = u.finding;
            if ("resolved".equals(f.detail.get("status"))) {
                last.remove(f.refId);
            } else {
                last.put(f.refId, f.detail.get("missing_from") + "-" + f.detail.get("missing_to"));
            }
        }
        List<String> r = new ArrayList<>();
        last.forEach((k, v) -> r.add(k + ":" + v));
        return r;
    }

    @Test
    void sequenceGapsEndTheSameWhateverOrderTheFilesArriveIn() throws Exception {
        // 1〜12 のうち 4,5 と 9 が届かない。順に届けば、抜けは f6(4-5)と f10(9)の2件。
        List<Integer> present = List.of(1, 2, 3, 6, 7, 8, 10, 11, 12);
        List<List<Integer>> orders = new ArrayList<>();
        orders.add(present);
        List<Integer> reversed = new ArrayList<>(present);
        java.util.Collections.reverse(reversed);
        orders.add(reversed);
        orders.add(List.of(7, 12, 1, 10, 3, 8, 2, 11, 6));
        orders.add(List.of(11, 6, 2, 12, 8, 1, 7, 3, 10));
        for (List<Integer> order : orders) {
            var h = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
            for (int seq : order) {
                h.processElement(header("f" + seq + ".csv", seq, "2026-12-11T10:00:00Z"), 0);
            }
            List<FindingUpdate> out = h.extractOutputValues();
            assertEquals(List.of("f10.csv:9-9", "f6.csv:4-5"), openGaps(out), "届いた順 " + order);
            assertEquals(2, out.stream().mapToInt(u -> u.countDelta).sum(), "アラームに足した数の合計 " + order);
            h.close();
        }
    }

    @Test
    void sequenceGapsEndTheSameForManyRandomOrders() throws Exception {
        // 4 つのパーティションから好きな速さで読まれるのと同じく、届く順は大きく入れ替わる。どの順でも、最後に開いている
        // 抜けは本当に届かなかった番号だけで、アラームに足した数の合計は抜けた番号の続きの数(VM で抜けが開いたまま残った件の確かめ)
        List<Integer> present = new ArrayList<>();
        for (int i = 1; i <= 60; i++) {
            if (i != 17 && i != 31 && i != 32 && i != 50) {
                present.add(i);
            }
        }
        java.util.Random rnd = new java.util.Random(7);
        for (int run = 0; run < 300; run++) {
            List<Integer> order = new ArrayList<>(present);
            java.util.Collections.shuffle(order, rnd);
            var h = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
            for (int seq : order) {
                h.processElement(header("f" + seq + ".csv", seq, "2026-12-11T10:00:00Z"), 0);
            }
            List<FindingUpdate> out = h.extractOutputValues();
            assertEquals(List.of("f18.csv:17-17", "f33.csv:31-32", "f51.csv:50-50"), openGaps(out), "届いた順 " + order);
            assertEquals(3, out.stream().mapToInt(u -> u.countDelta).sum(), "アラームに足した数の合計 " + order);
            h.close();
        }
    }

    @Test
    void sequenceIsTrackedPerElementAndStream() throws Exception {
        var h = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
        h.processElement(header("a1.csv", 10, "2026-12-11T10:00:00Z"), 0);
        // 別の装置、別の流れは別の連番
        h.processElement(Records.file(Fixtures.fileJson("b7.csv", "usage.csv", "NE_OTHER", 70L, "HEADER", null, null,
                "2026-12-11T10:01:00Z")), 0);
        h.processElement(Records.file(Fixtures.fileJson("c3.dat", "usage.fw", Fixtures.NE, 3L, "HEADER", null, null,
                "2026-12-11T10:02:00Z")), 0);
        h.processElement(header("a2.csv", 11, "2026-12-11T10:03:00Z"), 0);
        assertEquals(List.of(), h.extractOutputValues());
        h.close();
    }

    // --- FILE_COUNT_MISMATCH ---

    @Test
    void countMismatchOnTrailer() throws Exception {
        var h = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
        h.processElement(trailer("f1.csv", 1, 100, 100), 0);
        assertEquals(List.of(), h.extractOutputValues());
        h.processElement(trailer("f2.csv", 2, 100, 97), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("FILE_COUNT_MISMATCH:open"), controls(out));
        assertEquals("f2.csv", out.get(0).finding.refId);
        assertEquals(bd("100"), out.get(0).finding.expected);
        assertEquals(bd("97"), out.get(0).finding.actual);
        assertEquals("3", out.get(0).finding.detail.get("missing_count"));
        // 同じ TRAILER の再送は無視する
        h.processElement(trailer("f2.csv", 2, 100, 97), 0);
        assertEquals(1, h.extractOutputValues().size());
        h.close();
    }

    // --- MEDIATION_IN_OUT_DIFF ---

    @Test
    void mediationInOutDiff() throws Exception {
        var h = harness(new SmallChecks.LogChecks(new ChecksSettings(), () -> Fixtures.NOW), (LogEvent l) -> l.neToken);
        h.processElement(Records.log(Fixtures.logJson("2026-12-11T10:00:00Z", "f1.csv", 100, 100)), 0);
        assertEquals(List.of(), h.extractOutputValues());
        h.processElement(Records.log(Fixtures.logJson("2026-12-11T10:05:00Z", "f2.csv", 100, 97)), 0);
        h.processElement(Records.log(Fixtures.logJson("2026-12-11T10:05:00Z", "f2.csv", 100, 97)), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("MEDIATION_IN_OUT_DIFF:open"), controls(out), "再送は1回だけ");
        Finding f = out.get(0).finding;
        assertEquals("log", f.refType);
        assertEquals("f2.csv", f.refId);
        assertEquals(bd("100"), f.expected);
        assertEquals(bd("97"), f.actual);
        assertEquals("3", f.detail.get("lost"));
        assertEquals(Fixtures.NE, f.neToken);
        h.close();
        // FILE_CLOSE 以外のログは検査に入らない
        assertTrue(Records.log(Fixtures.logJson("2026-12-11T10:00:00Z", "f1.csv", 1, 2).replace("FILE_CLOSE", "PARTNER_SYNC"))
                == Records.SKIP);
    }

    // --- PARSE_REJECT ---

    @Test
    void parseReject() throws Exception {
        var h = harness(new SmallChecks.RejectChecks(new ChecksSettings(), () -> Fixtures.NOW),
                (Reject r) -> r.sourceFile != null ? r.source + "|" + r.sourceFile : r.source);
        h.processElement(Records.reject(Fixtures.rejectJson("usage.csv", "f1.csv", 7L, "BAD_FIELD_COUNT")), 0);
        h.processElement(Records.reject(Fixtures.rejectJson("usage.csv", "f1.csv", 7L, "BAD_FIELD_COUNT")), 0);
        h.processElement(Records.reject(Fixtures.rejectJson("usage.csv", "f1.csv", 8L, "BAD_MSISDN")), 0);
        h.processElement(Records.reject(Fixtures.rejectJson("recharge", null, null, "BAD_JSON")), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("PARSE_REJECT:open", "PARSE_REJECT:open", "PARSE_REJECT:open"), controls(out));
        assertEquals("usage", out.get(0).finding.refType);
        assertEquals("f1.csv:7", out.get(0).finding.refId);
        assertEquals("BAD_FIELD_COUNT", out.get(0).finding.detail.get("reason"));
        assertEquals("f1.csv", out.get(0).finding.sourceFile);
        assertEquals("recharge", out.get(2).finding.refType);
        assertEquals(out.get(0).alarmId, out.get(1).alarmId, "同じファイルは同じアラーム");
        h.close();
    }

    // --- SETTLEMENT_MISMATCH ---

    static SettleEvent roam(String id, String start, String rated) {
        return SettleEvent.of(Fixtures.usage(id, "roaming", "roam-voice", start, "60", rated, "T100", "P01"));
    }

    static SettleEvent line(long lineNo, long count, String amount) {
        return SettleEvent.of(Records.settlement(
                Fixtures.settlementJson("P01", "2026-12-11", "roam-voice", count, amount, lineNo)));
    }

    static SettleEvent closed() {
        return SettleEvent.closeOf(Records.file(Fixtures.fileJson("STL_P01_20261211.csv", "settlement", null, null,
                "TRAILER", 2L, 2L, "2026-12-12T02:00:01Z").replace("\"partner_id\":null", "\"partner_id\":\"P01\"")));
    }

    @Test
    void settlementMatchesAndMismatches() throws Exception {
        var h = harness(new SmallChecks.SettlementChecks(new ChecksSettings(), () -> Fixtures.NOW), SettleEvent::key);
        h.processElement(roam("R1", "2026-12-11T01:00:00Z", "5.00"), 0);
        h.processElement(roam("R2", "2026-12-11T23:59:59Z", "5.00"), 0);
        // 別の日の利用は別のキー
        h.processElement(roam("R3", "2026-12-12T00:00:00Z", "5.00"), 0);
        assertEquals(List.of(), h.extractOutputValues(), "精算の行が来るまでは判定しない");

        h.processElement(line(2, 2, "10.00"), 0);
        assertEquals(List.of(), h.extractOutputValues(), "件数も金額も合っている");

        // 同じ (サービス, rating_group) の行がもう1つある。合計して比べる: 件数が合わなくなった
        h.processElement(line(3, 1, "5.00"), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("SETTLEMENT_MISMATCH:open"), controls(out));
        Finding f = out.get(0).finding;
        assertEquals("settlement", f.refType);
        assertEquals("P01|2026-12-11|roaming|roam-voice", f.refId);
        assertEquals(bd("15.00"), f.expected);
        assertEquals(bd("10.00"), f.actual);
        assertEquals(bd("-5.00"), f.delta, "相手のほうが多い = こちらの取り漏れ");
        assertEquals("2", f.detail.get("our_count"));
        assertEquals("3", f.detail.get("partner_count"));
        assertEquals("P01", f.partnerId);
        assertEquals("2026-12-11T00:00:00Z", Fixtures.iso(f.eventMs));

        // 同じ行(同じファイルの同じ行番号)の再送は足さない
        h.processElement(line(3, 1, "5.00"), 0);
        h.processElement(line(2, 2, "10.00"), 0);
        assertEquals(1, h.extractOutputValues().size());

        // 遅れていた利用が届いて合う: 解消
        h.processElement(roam("R4", "2026-12-11T12:00:00Z", "5.00"), 0);
        out = h.extractOutputValues();
        assertEquals(List.of("SETTLEMENT_MISMATCH:open", "SETTLEMENT_MISMATCH:resolved"), controls(out));
        assertEquals(bd("-5.00"), out.get(1).prevDelta);

        // さらに届くと、今度はこちらが多い: もう一度開く
        h.processElement(roam("R5", "2026-12-11T13:00:00Z", "5.00"), 0);
        out = h.extractOutputValues();
        assertEquals("SETTLEMENT_MISMATCH:open", controls(out).get(2));
        assertEquals(bd("5.00"), out.get(2).finding.delta);
        h.close();
    }

    @Test
    void settlementAmountWithinTheExchangeToleranceIsNotAMismatch() throws Exception {
        // 相手先の額は為替と端数でずれる。件数が合っていて差が相手先の額の 0.5% 以内なら不一致にしない
        var h = harness(new SmallChecks.SettlementChecks(new ChecksSettings(), () -> Fixtures.NOW), SettleEvent::key);
        h.processElement(roam("R1", "2026-12-11T01:00:00Z", "500.00"), 0);
        h.processElement(roam("R2", "2026-12-11T02:00:00Z", "500.00"), 0);
        h.processElement(line(2, 2, "1004.00"), 0);       // +0.4%
        assertEquals(List.of(), h.extractOutputValues());
        h.close();

        var h2 = harness(new SmallChecks.SettlementChecks(new ChecksSettings(), () -> Fixtures.NOW), SettleEvent::key);
        h2.processElement(roam("R1", "2026-12-11T01:00:00Z", "500.00"), 0);
        h2.processElement(roam("R2", "2026-12-11T02:00:00Z", "500.00"), 0);
        h2.processElement(line(2, 2, "1006.00"), 0);      // +0.6%: 許容幅の外
        List<FindingUpdate> out = h2.extractOutputValues();
        assertEquals(List.of("SETTLEMENT_MISMATCH:open"), controls(out));
        assertEquals(bd("-6.00"), out.get(0).finding.delta);
        h2.close();
    }

    @Test
    void settlementCountsTheRecordsWeRejectedForThatPartner() throws Exception {
        // 相手先は 3 件を精算に数えたが、こちらは 1 件を取り込みで退けた(時刻の形が違う)。差はこちらの退けた分で、相手先との不一致ではない
        var h = harness(new SmallChecks.SettlementChecks(new ChecksSettings(), () -> Fixtures.NOW), SettleEvent::key);
        h.processElement(roam("R1", "2026-12-11T01:00:00Z", "5.00"), 0);
        h.processElement(roam("R2", "2026-12-11T02:00:00Z", "5.00"), 0);
        h.processElement(line(3, 3, "15.00"), 0);
        assertEquals(List.of("SETTLEMENT_MISMATCH:open"), controls(h.extractOutputValues()));
        Model.Reject r = new Model.Reject();
        r.source = "usage.csv";
        r.sourceFile = "USG_med-roam-01_20261211_000001.csv";
        r.lineNo = 7L;
        r.reason = "BAD_START_TIME";
        r.partnerId = "P01";
        r.usageDate = "2026-12-11";
        r.service = "roaming";
        r.ratingGroup = "roam-voice";
        r.ratedAmount = bd("5.00");
        h.processElement(SettleEvent.rejectedOf(r), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("SETTLEMENT_MISMATCH:open", "SETTLEMENT_MISMATCH:resolved"), controls(out));
        h.processElement(SettleEvent.rejectedOf(r), 0);    // 同じ行の再送は数えない
        assertEquals(2, h.extractOutputValues().size());
        h.close();
    }

    @Test
    void settlementCountDiffersButAmountEqual() throws Exception {
        var h = harness(new SmallChecks.SettlementChecks(new ChecksSettings(), () -> Fixtures.NOW), SettleEvent::key);
        h.processElement(roam("R1", "2026-12-11T01:00:00Z", "10.00"), 0);
        h.processElement(line(2, 2, "10.00"), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("SETTLEMENT_MISMATCH:open"), controls(out));
        assertEquals(bd("0.00"), out.get(0).finding.delta);
        h.close();
    }

    @Test
    void settlementLineOmittedByThePartnerIsFlaggedWhenTheFileCloses() throws Exception {
        var h = harness(new SmallChecks.SettlementChecks(new ChecksSettings(), () -> Fixtures.NOW), SettleEvent::key);
        h.processElement(roam("R1", "2026-12-11T01:00:00Z", "5.00"), 0);
        h.processElement(SettleEvent.of(Fixtures.usage("D1", "roaming", "roam-data", "2026-12-11T02:00:00Z", "1024",
                "7.00", "T100", "P01")), 0);
        h.processElement(line(2, 1, "5.00"), 0);
        assertEquals(List.of(), h.extractOutputValues(), "roam-voice は合っている。roam-data の行はまだ来ていないだけかもしれない");

        // 精算ファイルの末尾行: この相手・この日のファイルは読み終えた。roam-data の行は無かった。
        assertEquals("P01|2026-12-11", closed().key());
        h.processElement(closed(), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("SETTLEMENT_MISMATCH:open"), controls(out));
        Finding f = out.get(0).finding;
        assertEquals("P01|2026-12-11|roaming|roam-data", f.refId);
        assertEquals("NO_SETTLEMENT_LINE", f.detail.get("reason"));
        assertEquals(bd("0.00"), f.expected);
        assertEquals(bd("7.00"), f.actual);
        assertEquals(bd("7.00"), f.delta);
        assertEquals("roam-data", f.ratingGroup);
        assertEquals("STL_P01_20261211.csv", f.sourceFile);

        // 読み終えたあとに届いた利用も、行が無ければすぐ出る(訂正)
        h.processElement(SettleEvent.of(Fixtures.usage("D2", "roaming", "roam-data", "2026-12-11T03:00:00Z", "1024",
                "7.00", "T100", "P01")), 0);
        assertEquals("SETTLEMENT_MISMATCH:revised", controls(h.extractOutputValues()).get(1));
        // 行が遅れて届けば解消する(末尾行と行は別のトピックなので、順序は決まっていない)
        h.processElement(SettleEvent.of(Records.settlement(
                Fixtures.settlementJson("P01", "2026-12-11", "roam-data", 2, "14.00", 3L))), 0);
        assertEquals("SETTLEMENT_MISMATCH:resolved", controls(h.extractOutputValues()).get(2));
        h.close();
    }

    @Test
    void alarmKeepsTheEarliestDetectionTimeWhateverOrderFindingsArriveIn() throws Exception {
        // 後で検知した finding が先に届いても、アラームの最初に検知した時刻は、いちばん早く検知したもの
        var h = harness(new AlarmAggregator(new ChecksSettings()), (FindingUpdate u) -> u.alarmId);
        FindingUpdate late = usageFinding("RATING_MISMATCH", "R2", Fixtures.SUB, "2026-12-11T10:20:00Z", "0.50");
        FindingUpdate early = usageFinding("RATING_MISMATCH", "R1", Fixtures.SUB, "2026-12-11T10:05:00Z", "0.50");
        late.finding.detectedMs = java.time.Instant.parse("2026-12-11T10:22:00Z").toEpochMilli();
        early.finding.detectedMs = java.time.Instant.parse("2026-12-11T10:06:00Z").toEpochMilli();
        h.processElement(late, 0);
        h.processElement(early, 0);
        List<OutRecord> out = h.extractOutputValues();
        JsonNode last = racopilot.pipeline.common.Json.parseOrNull(out.get(out.size() - 1).value);
        assertEquals("2026-12-11T10:06:00Z", last.get("first_detected_at").asText());
        h.close();
    }

    @Test
    void alarmUpdateForExpiredStateIsDroppedInsteadOfRestartingFromZero() throws Exception {
        var h = harness(new AlarmAggregator(new ChecksSettings()), (FindingUpdate u) -> u.alarmId);
        // アラームの状態が TTL で消えたあとに、訂正や解消だけが遅れて届いた(足し込み先が無い)
        FindingUpdate open = usageFinding("RATING_MISMATCH", "R1", Fixtures.SUB, "2026-12-11T10:05:00Z", "0.50");
        h.processElement(Findings.resolved(open.finding, bd("0.50")), 0);
        h.processElement(Findings.revised(open.finding, bd("0.50")), 0);
        assertEquals(List.of(), h.extractOutputValues(), "件数 0 のアラームで本来のアラームを上書きしない");
        h.close();
    }

    @Test
    void sequenceWrapsAroundAfterTheLastNumber() throws Exception {
        var h = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
        // 6桁の連番。999997 の次に 999998, 999999, 1 が届かず 2 が届く
        h.processElement(header("USG_x_20261211_999996.csv", 999996, "2026-12-11T10:00:00Z"), 0);
        h.processElement(header("USG_x_20261211_999997.csv", 999997, "2026-12-11T10:01:00Z"), 0);
        h.processElement(header("USG_x_20261211_000002.csv", 2, "2026-12-11T10:02:00Z"), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("FILE_SEQUENCE_GAP:open"), controls(out));
        assertEquals("3", out.get(0).finding.detail.get("missing_count"));
        assertEquals("999998", out.get(0).finding.detail.get("missing_from"));
        assertEquals("1", out.get(0).finding.detail.get("missing_to"));
        // 一巡のあとも、抜けの検査は続く
        h.processElement(header("USG_x_20261211_000003.csv", 3, "2026-12-11T10:03:00Z"), 0);
        h.processElement(header("USG_x_20261211_000005.csv", 5, "2026-12-11T10:04:00Z"), 0);
        out = h.extractOutputValues();
        assertEquals(List.of("FILE_SEQUENCE_GAP:open", "FILE_SEQUENCE_GAP:open"), controls(out));
        assertEquals("4", out.get(1).finding.detail.get("missing_from"));
        // 一巡をまたぐ抜けに、遅れたファイルが届く: 999999 → 前側(999998)と後ろ側(1)に分かれる
        h.processElement(header("USG_x_20261211_999999.csv", 999999, "2026-12-11T10:05:00Z"), 0);
        h.processElement(header("USG_x_20261211_000001.csv", 1, "2026-12-11T10:06:00Z"), 0);
        h.processElement(header("USG_x_20261211_999998.csv", 999998, "2026-12-11T10:07:00Z"), 0);
        out = h.extractOutputValues();
        assertEquals(List.of("USG_x_20261211_000005.csv:4-4"), openGaps(out));
        // 一巡する前の番号が、もっと遅れて届いても、前に進んだとは見なさない
        h.processElement(header("USG_x_20261211_999990.csv", 999990, "2026-12-11T10:08:00Z"), 0);
        h.processElement(header("USG_x_20261211_000006.csv", 6, "2026-12-11T10:09:00Z"), 0);
        assertEquals(List.of("USG_x_20261211_000005.csv:4-4"), openGaps(h.extractOutputValues()));
        // 抜けなしの一巡(999999 → 1)は何も出さない
        var h2 = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
        h2.processElement(header("USG_y_20261211_999999.csv", 999999, "2026-12-11T10:00:00Z"), 0);
        h2.processElement(header("USG_y_20261211_000001.csv", 1, "2026-12-11T10:01:00Z"), 0);
        h2.processElement(header("USG_y_20261211_000002.csv", 2, "2026-12-11T10:02:00Z"), 0);
        assertEquals(List.of(), h2.extractOutputValues());
        h.close();
        h2.close();
    }

    @Test
    void sequenceResetStartsANewRunAndGapsAreStillFound() throws Exception {
        var h = harness(new OriginChecks(new ChecksSettings(), () -> Fixtures.NOW), FileEvent::origin);
        for (int seq = 1; seq <= 40; seq++) {
            h.processElement(header("USG_x_20261211_" + String.format("%06d", seq) + ".csv", seq, "2026-12-11T10:00:00Z"), 0);
        }
        // 装置の連番が振り直された: 次の日のファイルが 1 から始まる
        h.processElement(header("USG_x_20261212_000001.csv", 1, "2026-12-12T00:01:00Z"), 0);
        h.processElement(header("USG_x_20261212_000002.csv", 2, "2026-12-12T00:02:00Z"), 0);
        assertEquals(List.of(), h.extractOutputValues(), "振り直しそのものは抜けではない");
        // 振り直しのあとも、抜けは見つかる(前は「既に通り過ぎた番号」として全部無視していた)
        h.processElement(header("USG_x_20261212_000005.csv", 5, "2026-12-12T00:05:00Z"), 0);
        List<FindingUpdate> out = h.extractOutputValues();
        assertEquals(List.of("FILE_SEQUENCE_GAP:open"), controls(out));
        assertEquals("3", out.get(0).finding.detail.get("missing_from"));
        assertEquals("4", out.get(0).finding.detail.get("missing_to"));
        h.close();
    }

    // --- アラーム ---

    static FindingUpdate usageFinding(String control, String recordId, String sub, String start, String delta) {
        Model.Usage u = Records.usage(Fixtures.usageJson(sub, recordId, "voice", "local", start, "60", "1.00", "T100", null));
        Finding f = Findings.forUsage(control, u, Fixtures.NOW);
        f.delta = delta == null ? null : bd(delta);
        return Findings.opened(f);
    }

    @Test
    void alarmAccumulatesPerControlDimsAndHour() throws Exception {
        var h = harness(new AlarmAggregator(new ChecksSettings()), (FindingUpdate u) -> u.alarmId);
        FindingUpdate a = usageFinding("RATING_MISMATCH", "R1", Fixtures.SUB, "2026-12-11T10:05:00Z", "0.50");
        FindingUpdate b = usageFinding("RATING_MISMATCH", "R2", Fixtures.SUB2, "2026-12-11T10:55:00Z", "-0.20");
        FindingUpdate c = usageFinding("RATING_MISMATCH", "R3", Fixtures.SUB, "2026-12-11T10:30:00Z", "1.00");
        FindingUpdate nextHour = usageFinding("RATING_MISMATCH", "R4", Fixtures.SUB, "2026-12-11T11:00:00Z", "1.00");
        FindingUpdate otherControl = usageFinding("UNRATED_USAGE", "R5", Fixtures.SUB, "2026-12-11T10:05:00Z", "-1.00");
        assertEquals(a.alarmId, b.alarmId);
        assertEquals(a.alarmId, c.alarmId);
        assertTrue(!a.alarmId.equals(nextHour.alarmId) && !a.alarmId.equals(otherControl.alarmId));

        for (FindingUpdate u : List.of(a, b, c, nextHour, otherControl)) {
            h.processElement(u, 0);
        }
        List<OutRecord> out = h.extractOutputValues();
        assertEquals(5, out.size(), "finding 1件ごとにアラームを出し直す");
        JsonNode third = Json.parseOrNull(out.get(2).value);
        assertEquals("ra.alarm", out.get(2).topic);
        assertEquals(a.alarmId, out.get(2).key);
        assertEquals(a.alarmId, third.get("alarm_id").asText());
        assertNull(third.get("side"), "アラームは1種類なので side は無い");
        assertEquals("RATING_MISMATCH", third.get("control").asText());
        assertEquals("2026-12-11T10:00:00Z", third.get("bucket_start").asText());
        assertEquals(3, third.get("count").asLong());
        assertTrue(out.get(2).value.contains("\"amount_over\":1.50,\"amount_under\":0.20"));
        assertEquals(2, third.get("subscribers").asLong());
        assertEquals("2026-12-11T10:05:00Z", third.get("first_event_time").asText());
        assertEquals("2026-12-11T10:55:00Z", third.get("last_event_time").asText());
        assertEquals("open", third.get("status").asText());
        assertEquals("[\"R1\",\"R2\",\"R3\"]", third.get("sample_refs").toString());
        assertEquals("{\"cell_cluster\":\"C-118\",\"circle\":\"CIRCLE07\",\"ne_token\":\"" + Fixtures.NE
                + "\",\"rating_group\":\"local\",\"service\":\"voice\",\"tariff_id\":\"T100\"}", third.get("dims").toString());
        assertEquals(1, Json.parseOrNull(out.get(3).value).get("count").asLong());
        h.close();
    }

    @Test
    void alarmRevisionAndClearing() throws Exception {
        var h = harness(new AlarmAggregator(new ChecksSettings()), (FindingUpdate u) -> u.alarmId);
        FindingUpdate open = usageFinding("RATING_MISMATCH", "R1", Fixtures.SUB, "2026-12-11T10:05:00Z", "2.00");
        h.processElement(open, 0);
        // 訂正: 2.00 → 0.50
        FindingUpdate revised = usageFinding("RATING_MISMATCH", "R1", Fixtures.SUB, "2026-12-11T10:05:00Z", "0.50");
        revised.countDelta = 0;
        revised.prevDelta = bd("2.00");
        h.processElement(revised, 0);
        // 解消
        FindingUpdate resolved = usageFinding("RATING_MISMATCH", "R1", Fixtures.SUB, "2026-12-11T10:05:00Z", "0.00");
        resolved.countDelta = -1;
        resolved.prevDelta = bd("0.50");
        h.processElement(resolved, 0);

        List<OutRecord> out = h.extractOutputValues();
        assertTrue(out.get(1).value.contains("\"count\":1,\"amount_over\":0.50,\"amount_under\":0.00"));
        JsonNode last = Json.parseOrNull(out.get(2).value);
        assertEquals(0, last.get("count").asLong());
        assertEquals("cleared", last.get("status").asText());
        assertTrue(out.get(2).value.contains("\"amount_over\":0.00,\"amount_under\":0.00"));
        assertEquals("[]", last.get("sample_refs").toString());
        h.close();
    }

    @Test
    void alarmStateSurvivesRestoreAndKeepsFiveSamples() throws Exception {
        var h = harness(new AlarmAggregator(new ChecksSettings()), (FindingUpdate u) -> u.alarmId);
        List<FindingUpdate> input = new ArrayList<>();
        for (int i = 0; i < 300; i++) {
            input.add(usageFinding("RATING_MISMATCH", "R" + i, "98XX-CIRCLE07-SUB_" + i, "2026-12-11T10:05:00Z", "0.10"));
        }
        for (FindingUpdate u : input.subList(0, 200)) {
            h.processElement(u, 0);
        }
        OperatorSubtaskState snapshot = h.snapshot(1L, 1L);
        h.close();
        h = new KeyedOneInputStreamOperatorTestHarness<>(
                new KeyedProcessOperator<>(new AlarmAggregator(new ChecksSettings())), (FindingUpdate u) -> u.alarmId,
                Types.STRING);
        h.initializeState(snapshot);
        h.open();
        for (FindingUpdate u : input.subList(200, 300)) {
            h.processElement(u, 0);
        }
        List<OutRecord> out = h.extractOutputValues();
        JsonNode last = Json.parseOrNull(out.get(out.size() - 1).value);
        assertEquals(300, last.get("count").asLong());
        assertTrue(out.get(out.size() - 1).value.contains("\"amount_over\":30.00"));
        assertEquals(5, last.get("sample_refs").size());
        long subscribers = last.get("subscribers").asLong();
        assertTrue(subscribers >= 285 && subscribers <= 315, "概数: " + subscribers);
        h.close();
    }
}
