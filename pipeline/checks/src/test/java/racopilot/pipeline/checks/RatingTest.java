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
