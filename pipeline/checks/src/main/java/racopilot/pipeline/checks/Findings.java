package racopilot.pipeline.checks;

import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.TreeMap;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.Usage;
import racopilot.pipeline.common.Hashing;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;

/**
 * finding の組み立て、アラームの軸、JSON への書き出し。
 *
 * <p>finding_id は control と対象の ID から決まる。同じ対象の finding をもう一度出すとき(訂正、解消)は
 * 同じ ID になり、後の値が前の値を置き換える。detail.status が open / revised / resolved を表す。
 */
public final class Findings {
    private Findings() {}

    public static final String DUPLICATE_CHARGE = "DUPLICATE_CHARGE";
    public static final String RECHARGE_ARITHMETIC = "RECHARGE_ARITHMETIC";
    public static final String BALANCE_CONTINUITY = "BALANCE_CONTINUITY";
    public static final String FILE_SEQUENCE_GAP = "FILE_SEQUENCE_GAP";
    public static final String FILE_COUNT_MISMATCH = "FILE_COUNT_MISMATCH";
    public static final String MEDIATION_IN_OUT_DIFF = "MEDIATION_IN_OUT_DIFF";
    public static final String SETTLEMENT_MISMATCH = "SETTLEMENT_MISMATCH";
    public static final String PARSE_REJECT = "PARSE_REJECT";

    public static final long HOUR_MS = 3_600_000L;

    public static Finding create(String control, String refType, String refId, long eventMs, long detectedMs) {
        Finding f = new Finding();
        f.control = control;
        f.refType = refType;
        f.refId = refId;
        f.findingId = Hashing.id(control, refType, refId);
        f.eventMs = eventMs;
        f.detectedMs = detectedMs;
        return f;
    }

    public static Finding forUsage(String control, Usage u, long detectedMs) {
        Finding f = create(control, "usage", u.recordId, u.startMs, detectedMs);
        f.subToken = u.subToken;
        f.service = u.service;
        f.ratingGroup = u.ratingGroup;
        f.tariffId = u.tariffId;
        f.neToken = u.neToken;
        f.circle = u.circle;
        f.cellCluster = u.cellCluster;
        f.partnerId = u.partnerId;
        f.sourceFile = u.sourceFile;
        return f;
    }

    public static FindingUpdate opened(Finding f) {
        return update(f, 1, null, "open");
    }

    public static FindingUpdate revised(Finding f, BigDecimal prevDelta) {
        return update(f, 0, prevDelta, "revised");
    }

    public static FindingUpdate resolved(Finding f, BigDecimal prevDelta) {
        return update(f, -1, prevDelta, "resolved");
    }

    private static FindingUpdate update(Finding f, int countDelta, BigDecimal prevDelta, String status) {
        f.detail.put("status", status);
        FindingUpdate u = new FindingUpdate();
        u.finding = f;
        u.countDelta = countDelta;
        u.prevDelta = prevDelta;
        u.alarmId = alarmId(f);
        return u;
    }

    // --- アラームの軸 ---

    /**
     * アラームをまとめる軸。control ごとに、原因の場所を表す項目だけを使う。
     * 加入者やファイルのように細かすぎる項目は入れない。
     */
    public static Map<String, String> alarmDims(Finding f) {
        Map<String, String> d = new LinkedHashMap<>();
        switch (f.control) {
            case RECHARGE_ARITHMETIC:
            case BALANCE_CONTINUITY:
                put(d, "circle", f.circle);
                put(d, "channel", f.channel);
                break;
            case FILE_SEQUENCE_GAP:
            case FILE_COUNT_MISMATCH:
                put(d, "ne_token", f.neToken);
                put(d, "partner_id", f.partnerId);
                put(d, "stream", f.stream);
                break;
            case MEDIATION_IN_OUT_DIFF:
                put(d, "ne_token", f.neToken);
                break;
            case SETTLEMENT_MISMATCH:
                put(d, "partner_id", f.partnerId);
                put(d, "service", f.service);
                put(d, "rating_group", f.ratingGroup);
                break;
            case PARSE_REJECT:
                // 装置と入力の種類ごと。ファイルごとにすると、壊れた行のあるファイルの数だけアラームが立つ(本番の量では
                // 1 日に約 8 万件。どのファイルかは finding が持つ)
                put(d, "ne_token", f.neToken);
                put(d, "stream", f.stream);
                break;
            default:
                put(d, "service", f.service);
                put(d, "rating_group", f.ratingGroup);
                put(d, "tariff_id", f.tariffId);
                put(d, "ne_token", f.neToken);
                put(d, "circle", f.circle);
                put(d, "cell_cluster", f.cellCluster);
                put(d, "partner_id", f.partnerId);
        }
        return d;
    }

    public static long bucketStart(long eventMs) {
        return Math.floorDiv(eventMs, HOUR_MS) * HOUR_MS;
    }

    /** control + dims + 1時間の区切り のハッシュ。 */
    public static String alarmId(Finding f) {
        StringBuilder dims = new StringBuilder();
        for (Map.Entry<String, String> e : new TreeMap<>(alarmDims(f)).entrySet()) {
            dims.append(e.getKey()).append('=').append(e.getValue()).append(';');
        }
        return Hashing.id(f.control, dims.toString(), Json.iso(bucketStart(f.eventMs)));
    }

    private static void put(Map<String, String> d, String k, String v) {
        if (v != null) {
            d.put(k, v);
        }
    }

    // --- JSON ---

    public static OutRecord toRecord(Finding f) {
        ObjectNode n = Json.object();
        n.put("finding_id", f.findingId);
        n.put("control", f.control);
        n.put("ref_type", f.refType);
        n.put("ref_id", f.refId);
        n.put("sub_token", f.subToken);
        ObjectNode d = n.putObject("dims");
        d.put("service", f.service);
        d.put("rating_group", f.ratingGroup);
        d.put("tariff_id", f.tariffId);
        d.put("ne_token", f.neToken);
        d.put("circle", f.circle);
        d.put("cell_cluster", f.cellCluster);
        d.put("partner_id", f.partnerId);
        d.put("source_file", f.sourceFile);
        n.put("event_time", Json.iso(f.eventMs));
        n.put("expected", f.expected);
        n.put("actual", f.actual);
        n.put("delta", f.delta);
        ObjectNode detail = n.putObject("detail");
        for (Map.Entry<String, String> e : new TreeMap<>(f.detail).entrySet()) {
            detail.put(e.getKey(), e.getValue());
        }
        n.put("detected_at", Json.iso(f.detectedMs));
        String key = f.subToken != null ? f.subToken
                : f.sourceFile != null ? f.sourceFile : f.partnerId != null ? f.partnerId : f.findingId;
        return new OutRecord(Topics.RA_FINDING, key, Json.write(n));
    }

    static ArrayNode array(ObjectNode n, String field, Iterable<String> values) {
        ArrayNode a = n.putArray(field);
        for (String v : values) {
            a.add(v);
        }
        return a;
    }

    static BigDecimal money(BigDecimal v) {
        return v == null ? null : v.scale() < 2 ? v.setScale(2) : v;
    }
}
