package racopilot.pipeline.checks;

import java.math.BigDecimal;
import java.math.RoundingMode;
import racopilot.pipeline.checks.Model.Rate;
import racopilot.pipeline.checks.Model.TariffTable;
import racopilot.pipeline.checks.Model.TariffVersion;
import racopilot.pipeline.checks.Model.Usage;

/**
 * 料金の計算と、利用記録1件の判定。Flink に依存しない。
 *
 * <p>料金 = ceil(quantity / unit_size) * price_per_unit。rating_group が zero_rated_groups にあれば 0。
 * 版は start_time の時点で有効なもの(effective_from が start_time 以前で最も新しい版)。
 * 比較は BigDecimal で厳密に行う(小数2桁)。
 */
public final class Rating {
    private Rating() {}

    public static final String UNRATED_USAGE = "UNRATED_USAGE";
    public static final String RATING_MISMATCH = "RATING_MISMATCH";
    public static final String INVALID_ZERO_RATING = "INVALID_ZERO_RATING";

    /** 判定の結果。control が null なら問題なし。 */
    public static final class Verdict {
        public final String control;
        public final BigDecimal expected;
        public final BigDecimal delta;
        public final String reason;
        public final String docVersion;
        /** 料金表がまだ無い(または有効な版が無い)ので、届いたら判定し直す。 */
        public final boolean waitForTariff;

        Verdict(String control, BigDecimal expected, BigDecimal delta, String reason, String docVersion,
                boolean waitForTariff) {
            this.control = control;
            this.expected = expected;
            this.delta = delta;
            this.reason = reason;
            this.docVersion = docVersion;
            this.waitForTariff = waitForTariff;
        }
    }

    /**
     * 料金表から計算した金額。その (service, rating_group) の料金が版に無ければ null。
     */
    public static BigDecimal expectedAmount(String service, String ratingGroup, BigDecimal quantity, TariffVersion v) {
        if (v.zeroRatedGroups.contains(ratingGroup)) {
            return BigDecimal.ZERO.setScale(2);
        }
        for (Rate r : v.rates) {
            if (r.service.equals(service) && r.ratingGroup.equals(ratingGroup)) {
                if (r.unitSize.signum() <= 0) {
                    return null;
                }
                BigDecimal units = quantity.divide(r.unitSize, 0, RoundingMode.CEILING);
                return units.multiply(r.pricePerUnit).setScale(2, RoundingMode.HALF_UP);
            }
        }
        return null;
    }

    public static Verdict judge(Usage u, TariffTable table) {
        TariffVersion v = table == null ? null : table.effectiveAt(u.startMs);
        if (v == null) {
            String reason = table == null ? "TARIFF_NOT_IN_TABLE" : "NO_VERSION_EFFECTIVE";
            return new Verdict(UNRATED_USAGE, null, null, reason, null, true);
        }
        BigDecimal expected = expectedAmount(u.service, u.ratingGroup, u.quantity, v);
        if (expected == null) {
            // その (service, rating_group) の料金が文書に無い。
            // 0円で課金されていれば「zero-rated にしていないのに 0円」(取り決め 5.1 の INVALID_ZERO_RATING)。
            // 料金表の行の有無で control が変わらないようにする。本来の金額は分からないので delta は null。
            if (u.ratedAmount != null && u.ratedAmount.signum() == 0) {
                return new Verdict(INVALID_ZERO_RATING, null, null, "ZERO_CHARGE_NO_RATE_FOR_GROUP", v.docVersion, false);
            }
            return new Verdict(UNRATED_USAGE, null, null, "NO_RATE_FOR_GROUP", v.docVersion, false);
        }
        if (u.ratedAmount == null) {
            // 取り漏れ。本来の金額の分だけ負。
            return new Verdict(UNRATED_USAGE, expected, expected.negate(), "RATED_AMOUNT_EMPTY", v.docVersion, false);
        }
        if (u.ratedAmount.compareTo(expected) == 0) {
            return new Verdict(null, expected, null, null, v.docVersion, false);
        }
        BigDecimal delta = u.ratedAmount.subtract(expected);
        if (u.ratedAmount.signum() == 0) {
            return new Verdict(INVALID_ZERO_RATING, expected, delta, "ZERO_CHARGE_NOT_ZERO_RATED", v.docVersion, false);
        }
        return new Verdict(RATING_MISMATCH, expected, delta, null, v.docVersion, false);
    }
}
