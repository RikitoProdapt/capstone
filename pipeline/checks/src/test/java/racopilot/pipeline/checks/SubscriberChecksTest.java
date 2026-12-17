package racopilot.pipeline.checks;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static racopilot.pipeline.checks.Fixtures.bd;
import static racopilot.pipeline.checks.Fixtures.controls;
import static racopilot.pipeline.checks.Fixtures.ev;
import static racopilot.pipeline.checks.Fixtures.recharge;
import static racopilot.pipeline.checks.Fixtures.voice;

import java.util.ArrayList;
import java.util.List;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.runtime.checkpoint.OperatorSubtaskState;
import org.apache.flink.streaming.api.operators.co.CoBroadcastWithKeyedOperator;
import org.apache.flink.streaming.util.KeyedBroadcastOperatorTestHarness;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.SubEvent;
import racopilot.pipeline.checks.Model.TariffVersion;

/** 加入者ごとの検査。Flink の演算子そのものを、テスト用の枠(harness)で1件ずつ動かす。 */
class SubscriberChecksTest {
    KeyedBroadcastOperatorTestHarness<String, SubEvent, TariffVersion, FindingUpdate> h;
    int consumed;
    /** テストの時計。届いた時刻も、指定が無ければこの時刻。 */
    static final java.util.concurrent.atomic.AtomicLong CLOCK = new java.util.concurrent.atomic.AtomicLong(Fixtures.NOW);
    /** 届いた時刻を指定するテストの起点。時計の 15日前。 */
    static final long T0 = Fixtures.NOW - 15 * 86_400_000L;

    static KeyedBroadcastOperatorTestHarness<String, SubEvent, TariffVersion, FindingUpdate> harness(ChecksSettings s)
            throws Exception {
        return new KeyedBroadcastOperatorTestHarness<>(
                new CoBroadcastWithKeyedOperator<>(new SubscriberChecks(s, () -> CLOCK.get()),
                        List.of(SubscriberChecks.TARIFFS)),
                SubEvent::subToken, Types.STRING, 1, 1, 0);
    }

    @BeforeEach
    void setUp() throws Exception {
        CLOCK.set(Fixtures.NOW);
        h = harness(new ChecksSettings());
        h.open();
    }

    @AfterEach
    void tearDown() throws Exception {
        h.close();
    }

    /** 前回の呼び出しより後に出たものだけを返す。 */
    List<FindingUpdate> fresh() {
        List<FindingUpdate> all = h.extractOutputValues();
        List<FindingUpdate> out = new ArrayList<>(all.subList(consumed, all.size()));
        consumed = all.size();
        return out;
    }

    /** 最後に知らせた進み具合。 */
    long watermark = Long.MIN_VALUE;

    /**
     * いまの時計の時刻に届いた記録として流し、入力がそこまで進んだと知らせる(ふだんの、溜まりの無い流れ)。
     * 残高のつながりの判定は、進み具合がチャージの届いた時刻に達してから行われる。
     */
    void in(SubEvent e) throws Exception {
        h.processElement(e, CLOCK.get());
        watermark = Math.max(watermark + 1, CLOCK.get());
        h.processWatermark(watermark);
        h.processBroadcastWatermark(watermark);
    }

    void tariff(TariffVersion t) throws Exception {
        h.processBroadcastElement(t, CLOCK.get());
    }

    // --- 料金 ---

    @Test
    void correctlyRatedUsageRaisesNothing() throws Exception {
        tariff(Fixtures.t100());
        in(ev(voice("R1", "2026-12-11T10:00:00Z", "125", "1.50")));
        in(ev(Fixtures.usage("R2", "data", "zr-social", "2026-12-11T10:01:00Z", "4096", "0.00", "T100", null)));
        assertEquals(List.of(), fresh());
    }

    @Test
    void ratingMismatchUnratedAndInvalidZeroRating() throws Exception {
        tariff(Fixtures.t100());
        in(ev(voice("R1", "2026-12-11T10:00:00Z", "125", "2.00")));
        in(ev(voice("R2", "2026-12-11T10:01:00Z", "125", null)));
        in(ev(Fixtures.usage("R3", "data", "default", "2026-12-11T10:02:00Z", "2048", "0.00", "T100", null)));
        List<FindingUpdate> out = fresh();
        assertEquals(List.of("RATING_MISMATCH:open", "UNRATED_USAGE:open", "INVALID_ZERO_RATING:open"), controls(out));

        Finding mismatch = out.get(0).finding;
        assertEquals("usage", mismatch.refType);
        assertEquals("R1", mismatch.refId);
        assertEquals(Fixtures.SUB, mismatch.subToken);
        assertEquals(bd("1.50"), mismatch.expected);
        assertEquals(bd("2.00"), mismatch.actual);
        assertEquals(bd("0.50"), mismatch.delta);
        assertEquals("T100", mismatch.tariffId);
        assertEquals(Fixtures.NE, mismatch.neToken);
        assertEquals("C-118", mismatch.cellCluster);
        assertEquals(1, out.get(0).countDelta);

        Finding unrated = out.get(1).finding;
        assertEquals(bd("1.50"), unrated.expected);
        assertNull(unrated.actual);
        assertEquals(bd("-1.50"), unrated.delta);

        assertEquals(bd("-2.00"), out.get(2).finding.delta);
    }

    @Test
    void usageBeforeItsTariffIsHeldThenResolvedOrReclassified() throws Exception {
        // 料金表がまだ無い: すぐ UNRATED_USAGE を出し、記録は持っておく
        in(ev(voice("R-OK", "2026-12-11T10:00:00Z", "125", "1.50")));
        in(ev(voice("R-BAD", "2026-12-11T10:01:00Z", "125", "9.99")));
        in(ev(voice("R-EMPTY", "2026-12-11T10:02:00Z", "125", null)));
        in(ev(Fixtures.usage("R-OTHER", "voice", "local", "2026-12-11T10:03:00Z", "60", "0.50", "T999", null)));
        List<FindingUpdate> first = fresh();
        assertEquals(List.of("UNRATED_USAGE:open", "UNRATED_USAGE:open", "UNRATED_USAGE:open", "UNRATED_USAGE:open"),
                controls(first));
        assertEquals("TARIFF_NOT_IN_TABLE", first.get(0).finding.detail.get("reason"));
        assertNull(first.get(0).finding.delta);

        // 料金表が届く: 正しかったものは解消、違っていたものは RATING_MISMATCH に、空のものは金額つきに訂正
        tariff(Fixtures.t100());
        List<FindingUpdate> second = fresh();
        assertEquals(4, second.size());
        FindingUpdate okResolved = find(second, "UNRATED_USAGE", "R-OK");
        assertEquals("resolved", okResolved.finding.detail.get("status"));
        assertEquals(-1, okResolved.countDelta);
        assertEquals(first.get(0).finding.findingId, okResolved.finding.findingId, "同じ finding_id で置き換える");
        assertEquals(-1, find(second, "UNRATED_USAGE", "R-BAD").countDelta);
        FindingUpdate mismatch = find(second, "RATING_MISMATCH", "R-BAD");
        assertEquals(1, mismatch.countDelta);
        assertEquals(bd("8.49"), mismatch.finding.delta);
        FindingUpdate revised = find(second, "UNRATED_USAGE", "R-EMPTY");
        assertEquals(0, revised.countDelta);
        assertEquals("revised", revised.finding.detail.get("status"));
        assertEquals(bd("-1.50"), revised.finding.delta);

        // T999 は料金表に無いまま。もう一度別のタリフが届いても何も出ない。
        tariff(Fixtures.tariff("T200", "v1", "2026-01-01", "0.70"));
        assertEquals(List.of(), fresh());
        // T999 が届けば解消する
        tariff(Fixtures.tariff("T999", "v1", "2026-01-01", "0.50"));
        assertEquals(List.of("UNRATED_USAGE:resolved"), controls(fresh()));
    }

    static FindingUpdate find(List<FindingUpdate> list, String control, String refId) {
        return list.stream().filter(u -> u.finding.control.equals(control) && u.finding.refId.equals(refId))
                .findFirst().orElseThrow();
    }

    // --- 再送と重複課金 ---

    @Test
    void sameRecordIdAgainIsDroppedSilently() throws Exception {
        tariff(Fixtures.t100());
        in(ev(voice("R1", "2026-12-11T10:00:00Z", "125", "2.00")));
        assertEquals(1, fresh().size());
        in(ev(voice("R1", "2026-12-11T10:00:00Z", "125", "2.00")));
        in(ev(voice("R1", "2026-12-11T10:00:00Z", "125", "2.00")));
        assertEquals(List.of(), fresh(), "再送はアラームにしない");
    }

    @Test
    void duplicateChargeNeedsSameServiceStartQuantityAndDifferentRecordId() throws Exception {
        tariff(Fixtures.t100());
        in(ev(voice("R1", "2026-12-11T10:00:00Z", "125", "1.50")));
        // 量が違う、開始時刻が違う、サービスが違う: 重複ではない
        in(ev(voice("R2", "2026-12-11T10:00:00Z", "126", "1.50")));
        in(ev(voice("R3", "2026-12-11T10:00:01Z", "125", "1.50")));
        in(ev(Fixtures.usage("R4", "sms", "sms", "2026-12-11T10:00:00Z", "125", "12.50", "T100", null)));
        assertEquals(List.of(), fresh());
        // 同じ内容で record_id が違う: 重複課金
        in(ev(voice("R5", "2026-12-11T10:00:00Z", "125", "1.50")));
        List<FindingUpdate> out = fresh();
        assertEquals(List.of("DUPLICATE_CHARGE:open"), controls(out));
        assertEquals("R5", out.get(0).finding.refId);
        assertEquals("R1", out.get(0).finding.detail.get("first_record_id"));
        assertEquals(bd("1.50"), out.get(0).finding.delta, "二重に取った分だけ正");
        // 別の加入者の同じ内容は重複ではない
        in(ev(Records.usage(Fixtures.usageJson(Fixtures.SUB2, "R6", "voice", "local", "2026-12-11T10:00:00Z", "125",
                "1.50", "T100", null))));
        assertEquals(List.of(), fresh());
    }

    @Test
    void resendOfTheOriginalOrOfACopyIsDroppedWithoutASeparateIdSet() throws Exception {
        tariff(Fixtures.t100());
        in(ev(voice("O1", "2026-12-11T10:00:00Z", "125", "1.50")));
        in(ev(voice("C1", "2026-12-11T10:00:00Z", "125", "1.50")));
        assertEquals(List.of("DUPLICATE_CHARGE:open"), controls(fresh()));
        // 元の再送も、複製の再送も、fingerprint の項目の ID で見分けて捨てる(もう一度重複課金にしない)
        in(ev(voice("O1", "2026-12-11T10:00:00Z", "125", "1.50")));
        in(ev(voice("C1", "2026-12-11T10:00:00Z", "125", "1.50")));
        assertEquals(List.of(), fresh(), "再送はアラームにしない");
        // 3件目の別の複製は、重複課金
        in(ev(voice("C2", "2026-12-11T10:00:00Z", "125", "1.50")));
        assertEquals(List.of("DUPLICATE_CHARGE:open"), controls(fresh()));
    }

    @Test
    void duplicateIsTheRecordFromTheLaterFileEvenWhenItArrivesFirst() throws Exception {
        tariff(Fixtures.t100());
        // やり直しで作られたファイル(連番 200)の記録が、元のファイル(連番 123)の記録より先に届く
        String copy = Fixtures.usageJson(Fixtures.SUB, "R-copy", "voice", "local", "2026-12-11T10:00:00Z", "125", "1.50",
                "T100", null).replace("\"file_seq\":123", "\"file_seq\":200");
        in(ev(Records.usage(copy)));
        in(ev(voice("R-orig", "2026-12-11T10:00:00Z", "125", "1.50")));
        List<FindingUpdate> out = fresh();
        assertEquals(List.of("DUPLICATE_CHARGE:open"), controls(out));
        assertEquals("R-copy", out.get(0).finding.refId);
        assertEquals("R-orig", out.get(0).finding.detail.get("first_record_id"));
    }

    @Test
    void resendAndDuplicateAreRememberedOnlyWithinTheWindow() throws Exception {
        tariff(Fixtures.t100());
        long hour = 3_600_000L;
        h.setStateTtlProcessingTime(0);
        progress(0);
        in(ev(voice("W1", "2026-12-11T10:00:00Z", "125", "1.50")), 0);
        // 窓(6時間)の中: 再送は捨て、同じ内容で別の ID は重複課金
        in(ev(voice("W1", "2026-12-11T10:00:00Z", "125", "1.50")), 5 * hour);
        assertEquals(List.of(), fresh(), "再送はアラームにしない");
        in(ev(voice("W2", "2026-12-11T10:00:00Z", "125", "1.50")), 5 * hour);
        assertEquals(List.of("DUPLICATE_CHARGE:open"), controls(fresh()));
        // window の2倍の実時間(12時間)がたつと、再送の確かめも fingerprint も TTL で捨てる(ADR 0011。遅れた複製は
        // 流れの中では拾わない)
        h.setStateTtlProcessingTime(19 * hour);
        progress(19 * hour);
        in(ev(voice("W3", "2026-12-11T10:00:00Z", "125", "1.50")), 19 * hour);
        assertEquals(List.of(), fresh(), "窓より遅れて届いた複製は、流れの中では重複課金にしない");
    }

    @Test
    void perRecordStateExpiresEvenWhenTheSubscriberStaysQuiet() throws Exception {
        tariff(Fixtures.t100());
        long hour = 3_600_000L;
        h.setStateTtlProcessingTime(0);
        in(ev(voice("Q1", "2026-12-11T10:00:00Z", "125", "1.50")), 0);
        // 進み具合は止めたまま(窓で捨てる作業は動かない)。実時間だけが窓の2倍(12時間)を過ぎる
        h.setStateTtlProcessingTime(13 * hour);
        in(ev(voice("Q2", "2026-12-11T10:00:00Z", "125", "1.50")), 0);
        assertEquals(List.of(), fresh(), "fingerprint は実時間の TTL で捨てられていて、重複課金にしない");
    }

    // --- チャージ ---

    @Test
    void rechargeArithmetic() throws Exception {
        in(recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "12.50", "112.50"));
        assertEquals(List.of(), fresh());
        in(recharge("RC2", "2026-12-11T09:30:00Z", "100.00", "112.50", "202.50"));
        List<FindingUpdate> out = fresh();
        assertEquals(List.of("RECHARGE_ARITHMETIC:open"), controls(out));
        Finding f = out.get(0).finding;
        assertEquals("recharge", f.refType);
        assertEquals("RC2", f.refId);
        assertEquals(bd("212.50"), f.expected);
        assertEquals(bd("202.50"), f.actual);
        assertEquals(bd("10.00"), f.delta, "残高が本来より少ない = 加入者から取りすぎ");
        assertEquals("retail", f.channel);
        assertEquals("CIRCLE07", f.circle);
        // 同じチャージの再送は捨てる
        in(recharge("RC2", "2026-12-11T09:30:00Z", "100.00", "112.50", "202.50"));
        assertEquals(List.of(), fresh());
    }

    @Test
    void balanceContinuityHolds() throws Exception {
        tariff(Fixtures.t100());
        in(recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "0.00", "100.00"));
        in(ev(voice("R1", "2026-12-11T09:10:00Z", "125", "1.50")));
        in(ev(voice("R2", "2026-12-11T09:20:00Z", "60", "0.50")));
        // 開始時刻がチャージと同じ利用は、そのチャージより前に数える
        in(ev(voice("R3", "2026-12-11T10:00:00Z", "60", "0.50")));
        in(recharge("RC2", "2026-12-11T10:00:00Z", "50.00", "97.50", "147.50"));
        assertEquals(List.of(), fresh());
    }

    @Test
    void balanceContinuityBreaksWhenBalanceDroppedWithoutUsage() throws Exception {
        tariff(Fixtures.t100());
        in(recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "0.00", "100.00"));
        in(ev(voice("R1", "2026-12-11T09:10:00Z", "125", "1.50")));
        in(recharge("RC2", "2026-12-11T10:00:00Z", "50.00", "90.00", "140.00"));
        List<FindingUpdate> out = fresh();
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(out));
        Finding f = out.get(0).finding;
        assertEquals("RC2", f.refId);
        assertEquals(bd("98.50"), f.expected);
        assertEquals(bd("90.00"), f.actual);
        assertEquals(bd("8.50"), f.delta, "記録のない引き落とし 8.50");
        assertEquals("RC1", f.detail.get("previous_recharge_id"));
        assertEquals("1.50", f.detail.get("usage_sum"));
    }

    @Test
    void chargeOnALineWeRejectedCountsTowardsTheBalance() throws Exception {
        // 事業者は課金したが、こちらは取り込みで退けた行(量が N/A)。拾えた加入者・時刻・課金額で台帳に入れ、残高は合う
        tariff(Fixtures.t100());
        in(recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "0.00", "100.00"));
        in(ev(voice("R1", "2026-12-11T09:10:00Z", "125", "1.50")));
        Model.Reject r = new Model.Reject();
        r.source = "usage.csv";
        r.reason = "BAD_QUANTITY";
        r.recordId = "R2";
        r.subToken = voice("R1", "2026-12-11T09:10:00Z", "125", "1.50").subToken;
        r.eventMs = java.time.Instant.parse("2026-12-11T09:20:00Z").toEpochMilli();
        r.ratedAmount = bd("8.50");
        in(Model.SubEvent.unreadableOf(r));
        in(Model.SubEvent.unreadableOf(r));      // 同じ行の再送は一度だけ
        in(recharge("RC2", "2026-12-11T10:00:00Z", "50.00", "90.00", "140.00"));
        assertEquals(List.of(), fresh());
    }

    @Test
    void usageArrivingAfterTheRechargeRevisesThenResolvesTheFinding() throws Exception {
        tariff(Fixtures.t100());
        in(recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "0.00", "100.00"));
        // 2件の利用(合計 2.00)がまだ届いていないうちに、次のチャージが届く
        in(recharge("RC2", "2026-12-11T10:00:00Z", "50.00", "98.00", "148.00"));
        List<FindingUpdate> open = fresh();
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(open));
        assertEquals(bd("2.00"), open.get(0).finding.delta);

        in(ev(voice("R1", "2026-12-11T09:10:00Z", "125", "1.50")));
        List<FindingUpdate> revised = fresh();
        assertEquals(List.of("BALANCE_CONTINUITY:revised"), controls(revised));
        assertEquals(0, revised.get(0).countDelta);
        assertEquals(bd("2.00"), revised.get(0).prevDelta);
        assertEquals(bd("0.50"), revised.get(0).finding.delta);
        assertEquals(open.get(0).finding.findingId, revised.get(0).finding.findingId);
        assertEquals(open.get(0).alarmId, revised.get(0).alarmId, "同じアラームに足し込む");

        in(ev(voice("R2", "2026-12-11T09:20:00Z", "60", "0.50")));
        List<FindingUpdate> resolved = fresh();
        assertEquals(List.of("BALANCE_CONTINUITY:resolved"), controls(resolved));
        assertEquals(-1, resolved.get(0).countDelta);
        assertEquals(bd("0.50"), resolved.get(0).prevDelta);

        // チャージより後の利用は、この区間に入らない
        in(ev(voice("R3", "2026-12-11T10:30:00Z", "60", "0.50")));
        assertEquals(List.of(), fresh());
    }

    @Test
    void rechargeArrivingOutOfOrderIsPlacedByItsTimestamp() throws Exception {
        in(recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "0.00", "100.00"));
        // RC3 が RC2 より先に届く。間の RC2(+50)を知らないので、いったん差が出る
        in(recharge("RC3", "2026-12-11T11:00:00Z", "10.00", "150.00", "160.00"));
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(fresh()));
        in(recharge("RC2", "2026-12-11T10:00:00Z", "50.00", "100.00", "150.00"));
        assertEquals(List.of("BALANCE_CONTINUITY:resolved"), controls(fresh()));
    }

    @Test
    void firstKnownRechargeHasNoBaseline() throws Exception {
        in(recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "37.25", "137.25"));
        assertEquals(List.of(), fresh());
    }

    // --- 状態の保持と再開 ---

    static final long DAY = 86_400_000L;

    /** 届いた時刻(T0 からのミリ秒)を付けて流す(Kafka の記録の時刻にあたる)。 */
    void in(SubEvent e, long arrivedOffsetMs) throws Exception {
        h.processElement(e, T0 + arrivedOffsetMs);
    }

    /** 全パーティションが、届いた時刻でここまで進んだ。 */
    void progress(long arrivedOffsetMs) throws Exception {
        h.processWatermark(T0 + arrivedOffsetMs);
        h.processBroadcastWatermark(T0 + arrivedOffsetMs);
    }

    @Test
    void stateIsPrunedByArrivalProgressAndBalanceSurvivesFolding() throws Exception {
        tariff(Fixtures.t100());
        progress(0);
        in(recharge("RC1", "2026-12-01T09:00:00Z", "100.00", "0.00", "100.00"), 0);
        in(ev(voice("R1", "2026-12-01T10:00:00Z", "125", "1.50")), 0);
        // 8日後に届く記録(保持は7日)。古い確認用の記録は消えるが、課金の合計はチャージに畳まれて残る
        progress(8 * DAY);
        for (int i = 0; i < 20; i++) {
            in(ev(voice("N" + i, "2026-12-09T10:" + String.format("%02d", i) + ":00Z", "60", "0.50")), 8 * DAY);
        }
        assertEquals(List.of(), fresh());
        progress(9 * DAY);
        in(ev(voice("N-last", "2026-12-10T12:00:00Z", "60", "0.50")), 9 * DAY);
        // 1.50 + 20 * 0.50 + 0.50 = 12.00
        in(recharge("RC2", "2026-12-10T13:00:00Z", "50.00", "88.00", "138.00"), 9 * DAY);
        progress(9 * DAY + 1);
        assertEquals(List.of(), fresh(), "畳んだあとも残高はつながる");
        in(recharge("RC3", "2026-12-10T14:00:00Z", "50.00", "130.00", "180.00"), 9 * DAY + 1);
        progress(9 * DAY + 2);
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(fresh()));
        // window の2倍の実時間がたつと、record_id(fingerprint の項目)は TTL で忘れている(同じ ID がもう一度届くと、
        // 新しい記録として検査される)
        h.setStateTtlProcessingTime(9 * DAY);
        in(ev(voice("R1", "2026-12-01T10:00:00Z", "125", "9.00")), 9 * DAY);
        assertEquals(true, controls(fresh()).contains("RATING_MISMATCH:open"));
    }

    @Test
    void backlogReadingRechargesAheadOfUsageRaisesNothing() throws Exception {
        // 止まっていたあとのまとめ読みで、チャージのトピックが先に読まれた。利用はチャージより前に届いていた
        // (届いた時刻が早い)が、読むのが後になった。チャージより前に届いた記録を読み終えるまで判定しないので、
        // 「間の利用が 0」と見て鳴ることはない。
        tariff(Fixtures.t100());
        progress(0);
        in(recharge("RC1", "2026-11-30T09:00:00Z", "100.00", "0.00", "100.00"), 10);
        in(recharge("RC2", "2026-12-02T09:00:00Z", "50.00", "98.50", "148.50"), 11);
        in(recharge("RC3", "2026-12-06T09:00:00Z", "50.00", "148.00", "198.00"), 12);
        in(recharge("RC4", "2026-12-13T09:00:00Z", "50.00", "197.50", "247.50"), 13);
        assertEquals(List.of(), fresh(), "利用のトピックがまだ追いついていない");
        in(ev(voice("U1", "2026-12-01T10:00:00Z", "125", "1.50")), 1);
        in(ev(voice("U2", "2026-12-04T10:00:00Z", "60", "0.50")), 2);
        in(ev(voice("U3", "2026-12-10T10:00:00Z", "60", "0.50")), 3);
        progress(14);
        assertEquals(List.of(), fresh());
    }

    @Test
    void usageArrivingAfterTheRechargeRevisesTheVerdict() throws Exception {
        // 利用がチャージより後に届いた(本当に遅れた)。チャージの時点で判定して鳴り、利用が届いたら解消する。
        // 記録の時刻は 14日に広がっているが、届いた時刻はどれもほぼ同じなので、状態は消えない。
        tariff(Fixtures.t100());
        progress(0);
        in(recharge("RC1", "2026-11-30T09:00:00Z", "100.00", "0.00", "100.00"), 1);
        in(recharge("RC2", "2026-12-02T09:00:00Z", "50.00", "98.50", "148.50"), 2);
        in(recharge("RC3", "2026-12-06T09:00:00Z", "50.00", "148.00", "198.00"), 3);
        in(recharge("RC4", "2026-12-13T09:00:00Z", "50.00", "197.50", "247.50"), 4);
        assertEquals(List.of(), fresh(), "チャージより前に届いた記録を読み終えるまでは判定しない");
        progress(5);
        assertEquals(List.of("BALANCE_CONTINUITY:open", "BALANCE_CONTINUITY:open", "BALANCE_CONTINUITY:open"),
                controls(fresh()));
        // 新しい日の利用が先に、古い日の利用が後に届く
        in(ev(voice("U3", "2026-12-10T10:00:00Z", "60", "0.50")), 6);
        in(ev(voice("U2", "2026-12-04T10:00:00Z", "60", "0.50")), 7);
        in(ev(voice("U1", "2026-12-01T10:00:00Z", "125", "1.50")), 8);
        assertEquals(List.of("BALANCE_CONTINUITY:resolved", "BALANCE_CONTINUITY:resolved", "BALANCE_CONTINUITY:resolved"),
                controls(fresh()));
    }

    @Test
    void pendingRechargesShareOneTimerPerSubscriber() throws Exception {
        progress(0);
        // 利用の読み取りが遅れていて、進み具合が止まっている間にチャージが3件届く(溜まりを読むとき)
        in(recharge("RC1", "2026-12-01T09:00:00Z", "100.00", "0.00", "100.00"), 1000);
        in(recharge("RC2", "2026-12-02T09:00:00Z", "50.00", "100.00", "150.00"), 2000);
        in(recharge("RC3", "2026-12-03T09:00:00Z", "50.00", "140.00", "190.00"), 3000);
        assertEquals(1, h.numEventTimeTimers(), "判定待ちのタイマーは、いちばん早い待ちの1つだけ");
        progress(2500);
        assertEquals(List.of(), fresh(), "RC2 はつながっている");
        assertEquals(1, h.numEventTimeTimers(), "残りの待ち(RC3)の分を立て直す");
        progress(3500);
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(fresh()), "RC3 は 10.00 合わない");
        assertEquals(0, h.numEventTimeTimers());
    }

    @Test
    void findingStaysOpenWhenTheMissingUsageNeverArrivesWithinRetention() throws Exception {
        tariff(Fixtures.t100());
        progress(0);
        in(recharge("RC1", "2026-12-01T09:00:00Z", "100.00", "0.00", "100.00"), 0);
        in(recharge("RC2", "2026-12-02T09:00:00Z", "50.00", "98.50", "148.50"), DAY);
        in(recharge("RC3", "2026-12-03T09:00:00Z", "50.00", "148.50", "198.50"), 2 * DAY);
        progress(2 * DAY + 1);
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(fresh()));
        // 10日たっても届かない。RC1 は畳まれ、RC2 の finding は開いたまま残る
        progress(12 * DAY);
        in(recharge("RC4", "2026-12-13T09:00:00Z", "50.00", "198.50", "248.50"), 12 * DAY);
        progress(14 * DAY);
        in(recharge("RC5", "2026-12-15T09:00:00Z", "50.00", "248.50", "298.50"), 14 * DAY);
        progress(14 * DAY + 1);
        assertEquals(List.of(), fresh());
        // 保持期間を過ぎてから届いた課金では、判定をやり直さない(黙って解消しない)
        in(ev(voice("U1", "2026-12-01T10:00:00Z", "125", "1.50")), 14 * DAY);
        assertEquals(List.of(), fresh());
    }

    @Test
    void usageArrivingAfterTheWindowStillCorrectsTheFindingOfItsRecharge() throws Exception {
        tariff(Fixtures.t100());
        progress(0);
        in(recharge("RC1", "2026-12-01T09:00:00Z", "100.00", "0.00", "100.00"), 0);
        in(recharge("RC2", "2026-12-02T09:00:00Z", "50.00", "98.50", "148.50"), DAY);
        in(recharge("RC3", "2026-12-03T09:00:00Z", "50.00", "148.50", "198.50"), 2 * DAY);
        progress(2 * DAY + 1);
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(fresh()), "RC1 から RC2 の間の 1.50 がまだ届いていない");
        // 窓(1時間)を過ぎ、RC1 は畳まれる。課金は台帳に入れられないが、保持期間の内なので RC2 の差額は直す
        progress(3 * DAY);
        in(recharge("RC4", "2026-12-04T09:00:00Z", "50.00", "198.50", "248.50"), 3 * DAY);
        progress(3 * DAY + 1);
        assertEquals(List.of(), fresh());
        in(ev(voice("U1", "2026-12-01T10:00:00Z", "125", "1.50")), 3 * DAY);
        assertEquals(List.of("BALANCE_CONTINUITY:resolved"), controls(fresh()));
    }

    @Test
    void tariffVersionArrivingAfterTheUsageRejudgesIt() throws Exception {
        tariff(Fixtures.t100()); // v1: 60秒ごとに 0.50
        // 10:00 から有効な v2(0.80)が、まだ届いていない。10:05 の利用は v2 どおりに 0.80 で課金されている。
        in(ev(voice("AFTER", "2026-12-11T10:05:00Z", "60", "0.80")));
        in(ev(voice("BEFORE", "2026-12-11T09:55:00Z", "60", "0.50")));
        in(ev(voice("WRONG", "2026-12-11T10:06:00Z", "60", "0.50")));
        List<FindingUpdate> out = fresh();
        assertEquals(List.of("RATING_MISMATCH:open"), controls(out), "v1 しか知らないので、いまは不一致に見える");
        assertEquals("AFTER", out.get(0).finding.refId);

        tariff(Fixtures.tariff("T100", "v2", "2026-12-11T10:00:00Z", "0.80"));
        out = fresh();
        // finding を出している AFTER は、状態にあるのでここで判定し直す: v2 では合っていた(解消)。
        assertEquals(List.of("RATING_MISMATCH:resolved"), controls(out));
        FindingUpdate resolved = out.get(0);
        assertEquals("AFTER", resolved.finding.refId);
        assertEquals(bd("0.30"), resolved.prevDelta);

        // 正常と判定して捨てた利用は、流し直しの係が ClickHouse から引いて流し直す(v2 の有効開始より後のもの全部)。
        // WRONG は v1 の金額のままなので不一致になる。AFTER はもう正常なので何も出ない。
        in(SubEvent.rerateOf(voice("AFTER", "2026-12-11T10:05:00Z", "60", "0.80")));
        in(SubEvent.rerateOf(voice("WRONG", "2026-12-11T10:06:00Z", "60", "0.50")));
        out = fresh();
        assertEquals(List.of("RATING_MISMATCH:open"), controls(out));
        FindingUpdate opened = out.get(0);
        assertEquals("WRONG", opened.finding.refId);
        assertEquals(bd("-0.30"), opened.finding.delta);
        assertEquals("v2", opened.finding.detail.get("doc_version"));

        // 料金表が先に届いた場合と同じ結果になる
        h.close();
        h = harness(new ChecksSettings());
        h.open();
        consumed = 0;
        tariff(Fixtures.t100());
        tariff(Fixtures.tariff("T100", "v2", "2026-12-11T10:00:00Z", "0.80"));
        in(ev(voice("AFTER", "2026-12-11T10:05:00Z", "60", "0.80")));
        in(ev(voice("BEFORE", "2026-12-11T09:55:00Z", "60", "0.50")));
        in(ev(voice("WRONG", "2026-12-11T10:06:00Z", "60", "0.50")));
        out = fresh();
        assertEquals(List.of("RATING_MISMATCH:open"), controls(out));
        assertEquals("WRONG", out.get(0).finding.refId);
    }

    @Test
    void rechargesAtTheSameMillisecondAreOrderedByContentNotArrival() throws Exception {
        in(recharge("RC0", "2026-12-11T08:00:00Z", "10.00", "0.00", "10.00"));
        // 同じ時刻に2件。本来の順は A(10→60)、B(60→110)。B が先に届く。
        in(recharge("RC-B", "2026-12-11T09:00:00Z", "50.00", "60.00", "110.00"));
        in(recharge("RC-A", "2026-12-11T09:00:00Z", "50.00", "10.00", "60.00"));
        in(recharge("RC3", "2026-12-11T10:00:00Z", "50.00", "110.00", "160.00"));
        List<FindingUpdate> out = fresh();
        // B だけが届いた時点では A を知らないので一度開くが、A が届いたら解消する。最後に残るものは無い。
        int open = out.stream().mapToInt(u -> u.countDelta).sum();
        assertEquals(0, open, controls(out).toString());
        assertEquals(List.of("BALANCE_CONTINUITY:open", "BALANCE_CONTINUITY:resolved"), controls(out));
    }

    @Test
    void dormantSubscriberStateIsDroppedAsAWholeAfterTheStateTtl() throws Exception {
        tariff(Fixtures.t100());
        in(recharge("RC1", "2026-12-01T09:00:00Z", "100.00", "0.00", "100.00"));
        in(ev(voice("R1", "2026-12-01T10:00:00Z", "125", "1.50")));
        assertEquals(List.of(), fresh());
        // 保持期間の中(TTL の前)なら、これまでどおりつながりを確かめる
        CLOCK.addAndGet(5 * DAY);
        in(recharge("RC2", "2026-12-06T09:00:00Z", "50.00", "90.00", "140.00"));
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(fresh()));
        // 31日のあいだ記録が無かった(TTL は 30日)。次の記録で状態を全部捨てる: 一部だけ残った台帳で判定しない
        CLOCK.addAndGet(31 * DAY);
        in(recharge("RC3", "2027-01-06T09:00:00Z", "50.00", "0.00", "50.00"));
        assertEquals(List.of(), fresh(), "比べる相手は捨ててあるので、判定しない(誤った finding を出さない)");
        in(recharge("RC4", "2027-01-06T10:00:00Z", "50.00", "50.00", "100.00"));
        assertEquals(List.of(), fresh(), "捨てたあとは、新しい加入者と同じように続く");
        in(recharge("RC5", "2027-01-06T11:00:00Z", "50.00", "70.00", "120.00"));
        assertEquals(List.of("BALANCE_CONTINUITY:open"), controls(fresh()));
    }

    @Test
    void replayAfterRestoreDoesNotDoubleCount() throws Exception {
        tariff(Fixtures.t100());
        List<SubEvent> input = List.of(
                recharge("RC1", "2026-12-11T09:00:00Z", "100.00", "0.00", "100.00"),
                ev(voice("R1", "2026-12-11T09:10:00Z", "125", "2.00")),
                ev(voice("R2", "2026-12-11T09:10:00Z", "125", "2.00")),
                ev(voice("R3", "2026-12-11T09:20:00Z", "60", null)),
                recharge("RC2", "2026-12-11T10:00:00Z", "50.00", "90.00", "150.00"));
        for (SubEvent e : input) {
            in(e);
        }
        List<String> firstRun = controls(fresh());
        assertEquals(List.of("RATING_MISMATCH:open", "DUPLICATE_CHARGE:open", "RATING_MISMATCH:open",
                "UNRATED_USAGE:open", "RECHARGE_ARITHMETIC:open", "BALANCE_CONTINUITY:open"), firstRun);

        // チェックポイントを取り、新しい演算子に戻してから、同じ入力をもう一度流す
        OperatorSubtaskState snapshot = h.snapshot(1L, 1L);
        h.close();
        h = harness(new ChecksSettings());
        h.initializeState(snapshot);
        h.open();
        consumed = 0;
        for (SubEvent e : input) {
            in(e);
        }
        assertEquals(List.of(), fresh(), "戻したあとの再送では何も出ない");
        // 料金表(ブロードキャスト状態)も戻っている
        in(ev(voice("R9", "2026-12-11T09:30:00Z", "60", "0.50")));
        assertEquals(List.of("BALANCE_CONTINUITY:revised"), controls(fresh()));
    }
}
