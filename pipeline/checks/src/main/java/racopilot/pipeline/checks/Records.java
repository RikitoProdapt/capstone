package racopilot.pipeline.checks;

import com.fasterxml.jackson.databind.JsonNode;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.ZoneOffset;
import racopilot.pipeline.checks.Model.FileEvent;
import racopilot.pipeline.checks.Model.LogEvent;
import racopilot.pipeline.checks.Model.Rate;
import racopilot.pipeline.checks.Model.Recharge;
import racopilot.pipeline.checks.Model.Reject;
import racopilot.pipeline.checks.Model.SettlementLine;
import racopilot.pipeline.checks.Model.TariffVersion;
import racopilot.pipeline.checks.Model.Usage;
import racopilot.pipeline.common.Json;

/**
 * ra.* の JSON を型に読む。必要な項目が欠けていれば null を返す。
 * 評価用のラベル(gt_incident_id)はどこからも読まない。
 */
public final class Records {
    private Records() {}

    public static Usage usage(String json) {
        JsonNode n = Json.parseOrNull(json);
        if (n == null || !n.isObject()) {
            return null;
        }
        Usage u = new Usage();
        u.recordId = Json.text(n, "record_id");
        u.subToken = Json.text(n, "sub_token");
        u.circle = Json.text(n, "circle");
        u.service = Json.text(n, "service");
        u.ratingGroup = Json.text(n, "rating_group");
        u.startTime = Json.text(n, "start_time");
        Long start = Json.instantMs(u.startTime);
        u.quantity = Json.decimal(n, "quantity");
        u.cellCluster = Json.text(n, "cell_cluster");
        u.tariffId = Json.text(n, "tariff_id");
        u.ratedAmount = Json.decimal(n, "rated_amount");
        u.partnerId = Json.text(n, "partner_id");
        u.neToken = Json.text(n, "ne_token");
        u.sourceFile = Json.text(n, "source_file");
        u.fileSeq = Json.integer(n, "file_seq");
        u.lineNo = Json.integer(n, "line_no");
        if (u.recordId == null || u.subToken == null || u.service == null || u.ratingGroup == null || start == null
                || u.quantity == null || u.tariffId == null) {
            return null;
        }
        u.startMs = start;
        return u;
    }

    public static Recharge recharge(String json) {
        JsonNode n = Json.parseOrNull(json);
        if (n == null || !n.isObject()) {
            return null;
        }
        Recharge r = new Recharge();
        r.rechargeId = Json.text(n, "recharge_id");
        r.subToken = Json.text(n, "sub_token");
        r.circle = Json.text(n, "circle");
        r.channel = Json.text(n, "channel");
        r.amount = Json.decimal(n, "amount");
        r.balanceBefore = Json.decimal(n, "balance_before");
        r.balanceAfter = Json.decimal(n, "balance_after");
        r.ts = Json.text(n, "ts");
        Long ts = Json.instantMs(r.ts);
        if (r.rechargeId == null || r.subToken == null || r.amount == null || r.balanceBefore == null
                || r.balanceAfter == null || ts == null) {
            return null;
        }
        r.tsMs = ts;
        return r;
    }

    public static FileEvent file(String json) {
        JsonNode n = Json.parseOrNull(json);
        if (n == null || !n.isObject()) {
            return null;
        }
        FileEvent f = new FileEvent();
        f.sourceFile = Json.text(n, "source_file");
        f.stream = Json.text(n, "stream");
        f.neToken = Json.text(n, "ne_token");
        f.partnerId = Json.text(n, "partner_id");
        f.fileSeq = Json.integer(n, "file_seq");
        f.kind = Json.text(n, "kind");
        f.declaredCount = Json.integer(n, "declared_count");
        f.arrivedCount = Json.integer(n, "arrived_count");
        Long arrived = Json.instantMs(Json.text(n, "arrived_at"));
        if (f.stream == null || f.kind == null || arrived == null) {
            return null;
        }
        f.arrivedMs = arrived;
        return f;
    }

    /** ログ。検査に使う FILE_CLOSE だけを返す。それ以外は SKIP。読めなければ null。 */
    public static final LogEvent SKIP = new LogEvent();

    public static LogEvent log(String json) {
        JsonNode n = Json.parseOrNull(json);
        if (n == null || !n.isObject()) {
            return null;
        }
        String event = Json.text(n, "event");
        String ne = Json.text(n, "ne_token");
        Long ts = Json.instantMs(Json.text(n, "ts"));
        if (event == null || ne == null || ts == null) {
            return null;
        }
        if (!"FILE_CLOSE".equals(event)) {
            return SKIP;
        }
        JsonNode attrs = n.get("attrs");
        LogEvent l = new LogEvent();
        l.neToken = ne;
        l.tsMs = ts;
        l.event = event;
        l.file = Json.text(attrs, "file");
        l.recordsIn = Json.integer(attrs, "records_in");
        l.recordsOut = Json.integer(attrs, "records_out");
        return l;
    }

    public static SettlementLine settlement(String json) {
        JsonNode n = Json.parseOrNull(json);
        if (n == null || !n.isObject()) {
            return null;
        }
        SettlementLine s = new SettlementLine();
        s.partnerId = Json.text(n, "partner_id");
        s.usageDate = Json.text(n, "usage_date");
        s.service = Json.text(n, "service");
        s.ratingGroup = Json.text(n, "rating_group");
        Long count = Json.integer(n, "record_count");
        s.settledAmount = Json.decimal(n, "settled_amount");
        s.sourceFile = Json.text(n, "source_file");
        s.lineNo = Json.integer(n, "line_no");
        Long arrived = Json.instantMs(Json.text(n, "arrived_at"));
        if (s.partnerId == null || dayStartMs(s.usageDate) == null || s.service == null || s.ratingGroup == null
                || count == null || s.settledAmount == null || arrived == null) {
            return null;
        }
        s.recordCount = count;
        s.arrivedMs = arrived;
        return s;
    }

    public static Reject reject(String json) {
        JsonNode n = Json.parseOrNull(json);
        if (n == null || !n.isObject()) {
            return null;
        }
        Reject r = new Reject();
        r.source = Json.text(n, "source");
        r.sourceFile = Json.text(n, "source_file");
        r.lineNo = Json.integer(n, "line_no");
        r.reason = Json.text(n, "reason");
        r.neToken = Json.text(n, "ne_token");
        r.recordId = Json.text(n, "record_id");
        r.subToken = Json.text(n, "sub_token");
        r.eventMs = Json.instantMs(Json.text(n, "event_time"));
        r.partnerId = Json.text(n, "partner_id");
        r.usageDate = Json.text(n, "usage_date");
        r.service = Json.text(n, "service");
        r.ratingGroup = Json.text(n, "rating_group");
        r.ratedAmount = Json.decimal(n, "rated_amount");
        Long arrived = Json.instantMs(Json.text(n, "arrived_at"));
        if (r.source == null || arrived == null) {
            return null;
        }
        r.arrivedMs = arrived;
        return r;
    }

    public static TariffVersion tariff(String json) {
        JsonNode n = Json.parseOrNull(json);
        if (n == null || !n.isObject()) {
            return null;
        }
        TariffVersion t = new TariffVersion();
        t.tariffId = Json.text(n, "tariff_id");
        t.docVersion = Json.text(n, "doc_version");
        Long from = timeOrDayMs(Json.text(n, "effective_from"));
        if (t.tariffId == null || t.docVersion == null || from == null) {
            return null;
        }
        t.effectiveFromMs = from;
        JsonNode rates = n.get("rates");
        if (rates != null && rates.isArray()) {
            for (JsonNode r : rates) {
                Rate rate = new Rate();
                rate.service = Json.text(r, "service");
                rate.ratingGroup = Json.text(r, "rating_group");
                rate.unitSize = Json.decimal(r, "unit_size");
                rate.pricePerUnit = Json.decimal(r, "price_per_unit");
                if (rate.service == null || rate.ratingGroup == null || rate.unitSize == null
                        || rate.pricePerUnit == null) {
                    return null;
                }
                t.rates.add(rate);
            }
        }
        JsonNode zero = n.get("zero_rated_groups");
        if (zero != null && zero.isArray()) {
            for (JsonNode z : zero) {
                t.zeroRatedGroups.add(z.asText());
            }
        }
        return t;
    }

    /** 時刻(ISO 8601)か日付(YYYY-MM-DD、その日の 0 時 UTC)。 */
    static Long timeOrDayMs(String v) {
        Long t = Json.instantMs(v);
        return t != null ? t : dayStartMs(v);
    }

    static Long dayStartMs(String date) {
        if (date == null) {
            return null;
        }
        try {
            return LocalDate.parse(date).atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli();
        } catch (Exception e) {
            return null;
        }
    }

    static BigDecimal zeroIfNull(BigDecimal v) {
        return v == null ? BigDecimal.ZERO : v;
    }
}
