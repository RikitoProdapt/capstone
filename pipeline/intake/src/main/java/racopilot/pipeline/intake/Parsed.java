package racopilot.pipeline.intake;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.Map;

/**
 * 解析した結果(まだ平文)。intake の外に出さない。
 * record の toString が値を出さないように、すべて上書きしてある。
 */
public sealed interface Parsed {

    /** 利用ファイルの先頭行。 */
    record UsageHeader(String file, String neHost, long seq, Instant createdUtc) implements Parsed {
        @Override
        public String toString() {
            return "UsageHeader";
        }
    }

    /** 利用記録。 */
    record UsageLine(String recordId, String msisdn, String imsi, String imei, String service, Instant startTime,
            BigDecimal quantity, String cellId, String tariffId, BigDecimal ratedAmount, String ratingGroup,
            String partnerId, String gtIncidentId) implements Parsed {
        @Override
        public String toString() {
            return "UsageLine";
        }
    }

    /** ファイルの末尾行(利用、精算で共通)。 */
    record Trailer(String file, long declaredCount) implements Parsed {
        @Override
        public String toString() {
            return "Trailer";
        }
    }

    record SettlementHeader(String file, String partnerId, String usageDate) implements Parsed {
        @Override
        public String toString() {
            return "SettlementHeader";
        }
    }

    record SettlementRow(String partnerId, String usageDate, String service, String ratingGroup, long recordCount,
            BigDecimal settledAmount) implements Parsed {
        @Override
        public String toString() {
            return "SettlementRow";
        }
    }

    record Recharge(String rechargeId, String msisdn, String channel, BigDecimal amount, BigDecimal balanceBefore,
            BigDecimal balanceAfter, Instant timestamp) implements Parsed {
        @Override
        public String toString() {
            return "Recharge";
        }
    }

    /** ログの1行。attrs は書かれた順。residue は k=v でも msg でもなかった部分。 */
    record LogLine(Instant ts, String host, String ip, String level, String component, String event,
            Map<String, String> attrs, String message, String residue) implements Parsed {
        @Override
        public String toString() {
            return "LogLine";
        }
    }
}
