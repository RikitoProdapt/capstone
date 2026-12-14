package racopilot.pipeline.checks;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import org.junit.jupiter.api.Test;
import racopilot.pipeline.checks.Model.TariffTable;
import racopilot.pipeline.checks.Model.TariffVersion;
import racopilot.pipeline.checks.Rating.Verdict;

/** 料金の計算と判定。Flink なし。 */
class RatingTest {

    static TariffTable table(TariffVersion... versions) {
        TariffTable t = new TariffTable();
        for (TariffVersion v : versions) {
            t.put(v);
        }
        return t;
    }

    @Test
    void expectedAmountRoundsUnitsUp() {
        TariffVersion v = Fixtures.t100();
        assertEquals(new BigDecimal("0.50"), Rating.expectedAmount("voice", "local", new BigDecimal("1"), v));
        assertEquals(new BigDecimal("0.50"), Rating.expectedAmount("voice", "local", new BigDecimal("60"), v));
        assertEquals(new BigDecimal("1.00"), Rating.expectedAmount("voice", "local", new BigDecimal("61"), v));
        assertEquals(new BigDecimal("1.50"), Rating.expectedAmount("voice", "local", new BigDecimal("125"), v));
        assertEquals(new BigDecimal("0.00"), Rating.expectedAmount("voice", "local", BigDecimal.ZERO, v));
        assertEquals(new BigDecimal("3.00"), Rating.expectedAmount("data", "default", new BigDecimal("2049"), v));
        assertEquals(new BigDecimal("0.30"), Rating.expectedAmount("sms", "sms", new BigDecimal("3"), v));
        assertEquals(new BigDecimal("0.00"), Rating.expectedAmount("data", "zr-social", new BigDecimal("999999"), v));
        assertNull(Rating.expectedAmount("voice", "std", new BigDecimal("60"), v), "料金が版に無い");
    }

    @Test
    void correctChargeHasNoFinding() {
        Verdict v = Rating.judge(Fixtures.voice("R1", "2026-12-11T10:00:00Z", "125", "1.50"), table(Fixtures.t100()));
        assertNull(v.control);
        assertFalse(v.waitForTariff);
        // 小数の桁が違っても同じ金額なら一致
        assertNull(Rating.judge(Fixtures.voice("R1", "2026-12-11T10:00:00Z", "125", "1.5"), table(Fixtures.t100())).control);
        // zero-rated は 0 が正しい
        assertNull(Rating.judge(Fixtures.usage("R2", "data", "zr-social", "2026-12-11T10:00:00Z", "5000", "0.00", "T100", null),
                table(Fixtures.t100())).control);
    }

    @Test
    void mismatchOverAndUnder() {
        Verdict over = Rating.judge(Fixtures.voice("R1", "2026-12-11T10:00:00Z", "125", "2.00"), table(Fixtures.t100()));
        assertEquals(Rating.RATING_MISMATCH, over.control);
        assertEquals(new BigDecimal("1.50"), over.expected);
        assertEquals(new BigDecimal("0.50"), over.delta, "取りすぎは正");
        Verdict under = Rating.judge(Fixtures.voice("R1", "2026-12-11T10:00:00Z", "125", "1.49"), table(Fixtures.t100()));
        assertEquals(Rating.RATING_MISMATCH, under.control);
        assertEquals(new BigDecimal("-0.01"), under.delta, "取り漏れは負");
        // zero-rated なのに課金している
        Verdict zr = Rating.judge(Fixtures.usage("R2", "data", "zr-social", "2026-12-11T10:00:00Z", "5000", "4.00", "T100", null),
                table(Fixtures.t100()));
        assertEquals(Rating.RATING_MISMATCH, zr.control);
        assertEquals(new BigDecimal("4.00"), zr.delta);
    }

    @Test
    void zeroChargeOnNonZeroRatedGroup() {
        Verdict v = Rating.judge(Fixtures.usage("R1", "data", "default", "2026-12-11T10:00:00Z", "2048", "0.00", "T100", null),
                table(Fixtures.t100()));
        assertEquals(Rating.INVALID_ZERO_RATING, v.control);
        assertEquals(new BigDecimal("2.00"), v.expected);
        assertEquals(new BigDecimal("-2.00"), v.delta);
    }

    @Test
    void unratedCases() {
        Verdict empty = Rating.judge(Fixtures.voice("R1", "2026-12-11T10:00:00Z", "125", null), table(Fixtures.t100()));
        assertEquals(Rating.UNRATED_USAGE, empty.control);
        assertEquals("RATED_AMOUNT_EMPTY", empty.reason);
        assertEquals(new BigDecimal("-1.50"), empty.delta);
        assertFalse(empty.waitForTariff);

        Verdict unknown = Rating.judge(Fixtures.voice("R1", "2026-12-11T10:00:00Z", "125", "1.50"), null);
        assertEquals(Rating.UNRATED_USAGE, unknown.control);
        assertEquals("TARIFF_NOT_IN_TABLE", unknown.reason);
        assertNull(unknown.delta);
        assertTrue(unknown.waitForTariff);

        Verdict noRate = Rating.judge(Fixtures.usage("R1", "voice", "std", "2026-12-11T10:00:00Z", "60", "1.00", "T100", null),
                table(Fixtures.t100()));
        assertEquals(Rating.UNRATED_USAGE, noRate.control);
        assertEquals("NO_RATE_FOR_GROUP", noRate.reason);
        assertFalse(noRate.waitForTariff);
    }

    @Test
    void versionEffectiveAtStartTimeIsUsed() {
        TariffTable t = table(Fixtures.tariff("T100", "v2", "2026-12-11T12:00:00Z", "0.80"), Fixtures.t100());
        // 切り替え前は v1(0.50)、切り替え後は v2(0.80)
        assertNull(Rating.judge(Fixtures.voice("R1", "2026-12-11T11:59:59Z", "60", "0.50"), t).control);
        assertNull(Rating.judge(Fixtures.voice("R2", "2026-12-11T12:00:00Z", "60", "0.80"), t).control);
        Verdict old = Rating.judge(Fixtures.voice("R3", "2026-12-11T12:00:01Z", "60", "0.50"), t);
        assertEquals(Rating.RATING_MISMATCH, old.control);
        assertEquals("v2", old.docVersion);
        assertEquals(new BigDecimal("-0.30"), old.delta);
        // どの版もまだ有効でない時刻
        Verdict before = Rating.judge(Fixtures.voice("R4", "2025-12-31T23:59:59Z", "60", "0.50"), t);
        assertEquals("NO_VERSION_EFFECTIVE", before.reason);
        assertTrue(before.waitForTariff);
    }

    /** docintake が PDF から作って ra.tariff に出す形(料金の行は文書のまま、zero-rated は別の一覧、数は float と int)。 */
    static final String DOCINTAKE_TARIFF = "{\"tariff_id\": \"T100\", \"doc_version\": \"v3\", "
            + "\"effective_from\": \"2026-12-01T00:00:00Z\", \"name\": \"Smart 199\", \"circles\": [\"CIRCLE07\"], "
            + "\"pack_price\": 199.0, \"rates\": ["
            + "{\"service\": \"voice\", \"rating_group\": \"local\", \"unit\": \"sec\", \"unit_size\": 60, \"price_per_unit\": 0.5}, "
            + "{\"service\": \"data\", \"rating_group\": \"default\", \"unit\": \"KB\", \"unit_size\": 1024, \"price_per_unit\": 1.0}, "
            + "{\"service\": \"data\", \"rating_group\": \"zr-music\", \"unit\": \"KB\", \"unit_size\": 1024, \"price_per_unit\": 0.0}], "
            + "\"zero_rated_groups\": [\"zr-social\", \"zr-music\"], \"source_doc\": \"T100_v3.pdf\", \"clauses\": []}";

    @Test
    void zeroChargeIsClassifiedTheSameWhetherOrNotTheDocumentHasARateRow() {
        TariffVersion v = Records.tariff(DOCINTAKE_TARIFF);
        assertEquals("v3", v.docVersion);
        TariffTable t = table(v);
        // zero-rated の一覧にある: 料金の行が無くても(zr-social)、0.0 の行があっても(zr-music)、0円で正しい
        assertNull(Rating.judge(Fixtures.usage("Z1", "data", "zr-social", "2026-12-11T10:00:00Z", "2048", "0.00", "T100", null), t).control);
        assertNull(Rating.judge(Fixtures.usage("Z2", "data", "zr-music", "2026-12-11T10:00:00Z", "2048", "0.00", "T100", null), t).control);
        // 料金の行があり zero-rated でない(default)のに 0円: INVALID_ZERO_RATING、本来の金額が分かる
        Verdict priced = Rating.judge(Fixtures.usage("Z3", "data", "default", "2026-12-11T10:00:00Z", "2048", "0.00", "T100", null), t);
        assertEquals(Rating.INVALID_ZERO_RATING, priced.control);
        assertEquals(new BigDecimal("-2.00"), priced.delta);
        // 料金の行が無く zero-rated でもない(video)のに 0円: これも INVALID_ZERO_RATING(前は UNRATED_USAGE だった)
        Verdict unpriced = Rating.judge(Fixtures.usage("Z4", "data", "video", "2026-12-11T10:00:00Z", "2048", "0.00", "T100", null), t);
        assertEquals(Rating.INVALID_ZERO_RATING, unpriced.control);
        assertEquals("ZERO_CHARGE_NO_RATE_FOR_GROUP", unpriced.reason);
        assertNull(unpriced.delta, "本来の金額は文書から分からない");
        // 同じ group で金額が入っていない、または 0 でない: 料金が決められない = UNRATED_USAGE
        assertEquals(Rating.UNRATED_USAGE,
                Rating.judge(Fixtures.usage("Z5", "data", "video", "2026-12-11T10:00:00Z", "2048", null, "T100", null), t).control);
        assertEquals(Rating.UNRATED_USAGE,
                Rating.judge(Fixtures.usage("Z6", "data", "video", "2026-12-11T10:00:00Z", "2048", "3.00", "T100", null), t).control);
    }

    @Test
    void unreadableRecordIsDatedByItsArrivalNotByWhenItIsProcessed() throws Exception {
        long arrived = java.time.Instant.parse("2026-12-11T10:05:00Z").toEpochMilli();
        java.util.List<String> ids = new java.util.ArrayList<>();
        // 同じ記録を、別の時刻に処理する(止まっていたあとの読み直し)。アラームは同じでなければならない。
        for (long processedAt : new long[] {arrived + 1000, arrived + 3 * 86_400_000L}) {
            var h = org.apache.flink.streaming.util.ProcessFunctionTestHarnesses.forProcessFunction(new Router(() -> processedAt));
            h.processElement(new racopilot.pipeline.common.KafkaMsg("ra.usage", "k", "{not json", null).at(2, 77), arrived);
            Model.FindingUpdate u = h.getSideOutput(Router.UNREADABLE).poll().getValue();
            assertEquals(arrived, u.finding.eventMs);
            ids.add(u.alarmId);
            h.close();
        }
        assertEquals(ids.get(0), ids.get(1));
    }

    @Test
    void startWithoutStateReadsEverythingFromTheBeginningAndTariffsAlways() {
        java.util.Map<String, String> env = new java.util.HashMap<>();
        ChecksSettings def = ChecksSettings.fromEnv(env);
        assertEquals("earliest", def.startFrom);
        assertEquals(org.apache.kafka.clients.consumer.OffsetResetStrategy.EARLIEST,
                ChecksJob.startOffsets(def).getAutoOffsetResetStrategy());
        assertEquals(EARLIEST, startOffset(ChecksJob.startOffsets(def)), "前回のグループの位置は見ない");
        env.put("CHECKS_START_FROM", "committed");
        ChecksSettings committed = ChecksSettings.fromEnv(env);
        assertEquals(COMMITTED, startOffset(ChecksJob.startOffsets(committed)));
        // 料金表は、どの設定でも先頭から
        assertEquals(EARLIEST, startOffset(ChecksJob.tariffOffsets()));
        env.put("CHECKS_START_FROM", "latest");
        assertThrows(IllegalArgumentException.class, () -> ChecksSettings.fromEnv(env));
        // 入力のトピックは3つの入力に漏れなく分かれている
        java.util.List<String> all = new java.util.ArrayList<>(ChecksJob.SUBSCRIBER_TOPICS);
        all.addAll(ChecksJob.OTHER_TOPICS);
        all.add("ra.tariff");
        assertEquals(new java.util.TreeSet<>(ChecksJob.INPUT_TOPICS), new java.util.TreeSet<>(all));
        // トランザクションの期限は、既定で Kafka のブローカーの既定の上限(15分)。チェックポイント間隔より短くはできない
        assertEquals(900_000L, def.transactionTimeoutMs);
        env.put("KAFKA_TRANSACTION_TIMEOUT_MS", "5000");
        assertThrows(IllegalArgumentException.class, () -> ChecksSettings.fromEnv(env));
        env.remove("KAFKA_TRANSACTION_TIMEOUT_MS");
        // 状態の TTL は保持期間の2倍より短くできない
        env.put("CHECKS_START_FROM", "earliest");
        env.put("CHECKS_STATE_TTL_DAYS", "10");
        assertThrows(IllegalArgumentException.class, () -> ChecksSettings.fromEnv(env));
    }

    /** Kafka のコネクタの印: -2 = 先頭から、-3 = グループの位置から。 */
    static final long EARLIEST = -2L;
    static final long COMMITTED = -3L;

    static long startOffset(org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer init) {
        org.apache.kafka.common.TopicPartition tp = new org.apache.kafka.common.TopicPartition("ra.usage", 0);
        return init.getPartitionOffsets(java.util.List.of(tp), null).get(tp);
    }

    @Test
    void aQuietPartitionIsNeverDroppedFromArrivalProgress() {
        // idleness を付けると、実時間で静かなパーティションが計算から外れ、まとめ読みの途中で進み具合が跳ぶ。
        var generator = ChecksJob.arrivalProgress().createWatermarkGenerator(null);
        assertFalse(generator.getClass().getName().contains("Idleness"), generator.getClass().getName());
        java.util.List<Long> marks = new java.util.ArrayList<>();
        java.util.List<String> idle = new java.util.ArrayList<>();
        org.apache.flink.api.common.eventtime.WatermarkOutput out = new org.apache.flink.api.common.eventtime.WatermarkOutput() {
            @Override
            public void emitWatermark(org.apache.flink.api.common.eventtime.Watermark w) {
                marks.add(w.getTimestamp());
            }

            @Override
            public void markIdle() {
                idle.add("idle");
            }

            @Override
            public void markActive() {}
        };
        generator.onEvent(null, 1000L, out);
        generator.onPeriodicEmit(out);
        generator.onPeriodicEmit(out);
        assertEquals(java.util.List.of(), idle);
        assertTrue(marks.stream().allMatch(m -> m <= 1000L));
        // ファイル・ログ・精算・料金表の入力は、進み具合を縛らない
        marks.clear();
        ChecksJob.unconstrained().createWatermarkGenerator(null).onPeriodicEmit(out);
        assertEquals(java.util.List.of(Long.MAX_VALUE - 1), marks);
    }

    @Test
    void checksDoesNotSeeTheMaskingModuleOrLabels() {
        // checks は masking に依存しない(鍵を扱うクラスがクラスパスに無い)
        assertThrows(ClassNotFoundException.class, () -> Class.forName("racopilot.pipeline.masking.Masker"));
        assertThrows(ClassNotFoundException.class, () -> Class.forName("racopilot.pipeline.intake.IntakeProcessor"));
        // 評価用のラベルを読むトピックは入力に無い
        assertFalse(ChecksJob.INPUT_TOPICS.contains("eval.label"));
        for (java.lang.reflect.Field f : Model.Usage.class.getFields()) {
            assertFalse(f.getName().toLowerCase().contains("incident"));
        }
    }
}
