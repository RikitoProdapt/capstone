package racopilot.pipeline.intake;

import com.fasterxml.jackson.databind.JsonNode;
import java.math.BigDecimal;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.intake.Parsed.Recharge;
import racopilot.pipeline.masking.Masker;

/** チャージ(JSON)の解析。 */
public final class RechargeParser {
    private RechargeParser() {}

    public static Recharge parse(String value) throws RejectException {
        JsonNode n = Json.parseOrNull(value);
        if (n == null || !n.isObject()) {
            throw new RejectException("BAD_JSON");
        }
        String id = Fields.recordId(Json.text(n, "recharge_id"), "BAD_RECHARGE_ID");
        String msisdn = Json.text(n, "msisdn");
        if (Masker.normaliseMsisdn(msisdn) == null) {
            throw new RejectException("BAD_MSISDN");
        }
        String channel = Json.text(n, "channel");
        if (channel == null || !Fields.CHANNELS.contains(channel)) {
            throw new RejectException("BAD_CHANNEL");
        }
        return new Recharge(id, msisdn, channel, money(n, "amount"), money(n, "balance_before"),
                money(n, "balance_after"), Fields.time(Json.text(n, "timestamp"), "BAD_TIMESTAMP"));
    }

    private static BigDecimal money(JsonNode n, String field) throws RejectException {
        JsonNode v = n.get(field);
        if (v == null || v.isNull() || !(v.isNumber() || v.isTextual())) {
            throw new RejectException("BAD_AMOUNT");
        }
        return Fields.money(v.isNumber() ? v.decimalValue().toPlainString() : v.asText(), "BAD_AMOUNT");
    }
}
