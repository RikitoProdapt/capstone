package racopilot.pipeline.checks;

import java.math.BigDecimal;
import java.util.List;
import java.util.stream.Collectors;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.Recharge;
import racopilot.pipeline.checks.Model.SubEvent;
import racopilot.pipeline.checks.Model.TariffVersion;
import racopilot.pipeline.checks.Model.Usage;
import racopilot.pipeline.common.Json;

/** テスト用の記録の組み立て。値はすべてマスク済みの形。 */
final class Fixtures {
    private Fixtures() {}

    static final String SUB = "98XX-CIRCLE07-SUB_I4LO4P5GFFQE";
    static final String SUB2 = "98XX-CIRCLE07-SUB_AAAAAAAAAAAA";
    static final String NE = "NE_ORGYTPFI2TTR";
    static final long NOW = 1797000000000L;

    /** タリフ T100 の JSON。local: 60秒ごとに 0.50、data default: 1024KB ごとに 1.00、zr-social は 0。 */
    static String tariffJson(String tariffId, String docVersion, String effectiveFrom, String localPrice) {
        return "{\"tariff_id\":\"" + tariffId + "\",\"doc_version\":\"" + docVersion + "\",\"effective_from\":\""
                + effectiveFrom + "\",\"name\":\"Plan\",\"circles\":[\"CIRCLE07\"],\"pack_price\":199.00,\"rates\":["
                + "{\"service\":\"voice\",\"rating_group\":\"local\",\"unit\":\"sec\",\"unit_size\":60,\"price_per_unit\":"
                + localPrice + "},"
                + "{\"service\":\"data\",\"rating_group\":\"default\",\"unit\":\"KB\",\"unit_size\":1024,\"price_per_unit\":1.00},"
                + "{\"service\":\"sms\",\"rating_group\":\"sms\",\"unit\":\"count\",\"unit_size\":1,\"price_per_unit\":0.10},"
                + "{\"service\":\"roaming\",\"rating_group\":\"roam-voice\",\"unit\":\"sec\",\"unit_size\":60,\"price_per_unit\":5.00}"
                + "],\"zero_rated_groups\":[\"zr-social\"],\"source_doc\":\"T100.pdf\",\"clauses\":[]}";
    }

    static TariffVersion tariff(String tariffId, String docVersion, String effectiveFrom, String localPrice) {
        return Records.tariff(tariffJson(tariffId, docVersion, effectiveFrom, localPrice));
    }

    static TariffVersion t100() {
        return tariff("T100", "v1", "2026-01-01", "0.50");
    }

    static String usageJson(String sub, String recordId, String service, String group, String start, String quantity,
            String rated, String tariffId, String partner) {
        return "{\"record_id\":\"" + recordId + "\",\"sub_token\":\"" + sub + "\",\"imsi_token\":\"IMSI_X\","
                + "\"imei_token\":\"IMEI_X\",\"circle\":\"CIRCLE07\",\"service\":\"" + service + "\",\"rating_group\":\""
                + group + "\",\"unit\":\"sec\",\"start_time\":\"" + start + "\",\"quantity\":" + quantity
                + ",\"cell_token\":\"CELL_X\",\"cell_cluster\":\"C-118\",\"tariff_id\":\"" + tariffId
                + "\",\"rated_amount\":" + (rated == null ? "null" : rated) + ",\"partner_id\":"
                + (partner == null ? "null" : "\"" + partner + "\"") + ",\"ne_token\":\"" + NE
                + "\",\"source_file\":\"USG_med-gw-01_20261211_000123.csv\",\"file_seq\":123,\"line_no\":2,"
                + "\"format\":\"csv\",\"arrived_at\":\"2026-12-11T10:10:00Z\"}";
    }

    /** voice / local の利用。 */
    static Usage voice(String recordId, String start, String seconds, String rated) {
        return Records.usage(usageJson(SUB, recordId, "voice", "local", start, seconds, rated, "T100", null));
    }

    static Usage usage(String recordId, String service, String group, String start, String quantity, String rated,
            String tariffId, String partner) {
        return Records.usage(usageJson(SUB, recordId, service, group, start, quantity, rated, tariffId, partner));
    }

    static SubEvent ev(Usage u) {
        return SubEvent.of(u);
    }

    static String rechargeJson(String sub, String id, String ts, String amount, String before, String after) {
        return "{\"recharge_id\":\"" + id + "\",\"sub_token\":\"" + sub + "\",\"circle\":\"CIRCLE07\","
                + "\"channel\":\"retail\",\"amount\":" + amount + ",\"balance_before\":" + before
                + ",\"balance_after\":" + after + ",\"ts\":\"" + ts + "\",\"arrived_at\":\"2026-12-11T10:10:00Z\"}";
    }

    static SubEvent recharge(String id, String ts, String amount, String before, String after) {
        Recharge r = Records.recharge(rechargeJson(SUB, id, ts, amount, before, after));
        return SubEvent.of(r);
    }

    static String fileJson(String file, String stream, String ne, Long seq, String kind, Long declared, Long arrived,
            String arrivedAt) {
        return "{\"source_file\":\"" + file + "\",\"stream\":\"" + stream + "\",\"ne_token\":"
                + (ne == null ? "null" : "\"" + ne + "\"") + ",\"partner_id\":null,\"file_seq\":" + seq
                + ",\"kind\":\"" + kind + "\",\"declared_count\":" + declared + ",\"arrived_count\":" + arrived
                + ",\"arrived_at\":\"" + arrivedAt + "\"}";
    }

    static String logJson(String ts, String file, long in, long out) {
        return "{\"ts\":\"" + ts + "\",\"ne_token\":\"" + NE + "\",\"net_token\":\"NET_2BDR2ZW4.XAY2\",\"level\":\"INFO\","
                + "\"component\":\"mediation\",\"event\":\"FILE_CLOSE\",\"attrs\":{\"file\":\"" + file
                + "\",\"seq\":\"1\",\"records_in\":\"" + in + "\",\"records_out\":\"" + out
                + "\"},\"message\":\"closed\",\"arrived_at\":\"2026-12-11T10:10:00Z\"}";
    }

    static String settlementJson(String partner, String date, String group, long count, String amount) {
        return settlementJson(partner, date, group, count, amount, null);
    }

    static String settlementJson(String partner, String date, String group, long count, String amount, Long lineNo) {
        return "{\"partner_id\":\"" + partner + "\",\"usage_date\":\"" + date + "\",\"service\":\"roaming\","
                + "\"rating_group\":\"" + group + "\",\"record_count\":" + count + ",\"settled_amount\":" + amount
                + ",\"source_file\":\"STL_" + partner + "_20261211.csv\",\"line_no\":" + lineNo
                + ",\"arrived_at\":\"2026-12-12T02:00:00Z\"}";
    }

    static String rejectJson(String source, String file, Long lineNo, String reason) {
        return "{\"source\":\"" + source + "\",\"source_file\":" + (file == null ? "null" : "\"" + file + "\"")
                + ",\"line_no\":" + lineNo + ",\"reason\":\"" + reason + "\",\"arrived_at\":\"2026-12-11T10:10:00Z\"}";
    }

    static List<String> controls(List<FindingUpdate> updates) {
        return updates.stream().map(u -> u.finding.control + ":" + u.finding.detail.get("status"))
                .collect(Collectors.toList());
    }

    static BigDecimal bd(String v) {
        return new BigDecimal(v);
    }

    static String iso(long ms) {
        return Json.iso(ms);
    }
}
