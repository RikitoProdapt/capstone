package racopilot.pipeline.intake;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;
import racopilot.pipeline.intake.Parsed.LogLine;
import racopilot.pipeline.intake.Parsed.Recharge;
import racopilot.pipeline.intake.Parsed.SettlementHeader;
import racopilot.pipeline.intake.Parsed.SettlementRow;
import racopilot.pipeline.intake.Parsed.Trailer;
import racopilot.pipeline.intake.Parsed.UsageHeader;
import racopilot.pipeline.intake.Parsed.UsageLine;
import racopilot.pipeline.masking.Masker;

/**
 * 平文の1行を、マスク済みの記録に変える。Flink に依存しない。
 * 解釈できない行は ra.reject に理由のコードだけを出す。行の中身は出さない。
 */
public final class IntakeProcessor {
    public static final String SRC_USAGE_CSV = "usage.csv";
    public static final String SRC_USAGE_FW = "usage.fw";
    public static final String SRC_RECHARGE = "recharge";
    public static final String SRC_LOG = "log";
    public static final String SRC_SETTLEMENT = "settlement";

    private static final Map<String, String> UNIT_BY_GROUP = Map.of(
            "local", "sec", "std", "sec", "sms", "count", "default", "KB", "zr-social", "KB", "zr-edu", "KB",
            "roam-voice", "sec", "roam-data", "KB", "roam-sms", "count");
    private static final Map<String, String> UNIT_BY_SERVICE = Map.of("voice", "sec", "sms", "count", "data", "KB");
    private static final Pattern SECRET_KEY = Pattern.compile(
            "(?i)(api[_-]?key|password|passwd|secret|token|authorization|credential)");
    private static final Pattern ACCOUNT_KEY =
            Pattern.compile("(?:.*_)?(?:account|acct)(?:_no|_id|_number|_num)?");
    private static final Pattern RECORD_REF = Pattern.compile("[A-Za-z0-9][A-Za-z0-9_.:-]{0,39}");

    private final Masker masker;

    public IntakeProcessor(Masker masker) {
        this.masker = masker;
    }

    /** トピック名から入力の種類へ。知らないトピックは null。 */
    public static String sourceOf(String topic) {
        if (topic == null) {
            return null;
        }
        switch (topic) {
            case Topics.OP_USAGE_CSV:
                return SRC_USAGE_CSV;
            case Topics.OP_USAGE_FW:
                return SRC_USAGE_FW;
            case Topics.OP_RECHARGE:
                return SRC_RECHARGE;
            case Topics.OP_LOG:
                return SRC_LOG;
            case Topics.OP_SETTLEMENT:
                return SRC_SETTLEMENT;
            default:
                return null;
        }
    }

    /** ファイルの文脈が要る入力か。 */
    public static boolean needsFileContext(String topic) {
        return Topics.OP_USAGE_CSV.equals(topic) || Topics.OP_USAGE_FW.equals(topic)
                || Topics.OP_SETTLEMENT.equals(topic);
    }

    public List<OutRecord> process(String topic, String key, Long lineNo, String value, FileCtxStore store, long nowMs) {
        List<OutRecord> out = new ArrayList<>(2);
        String source = sourceOf(topic);
        String arrivedAt = Json.iso(nowMs);
        if (source == null) {
            return out;
        }
        try {
            switch (source) {
                case SRC_USAGE_CSV:
                case SRC_USAGE_FW:
                    usage(source, key, lineNo, value, store, arrivedAt, out);
                    break;
                case SRC_SETTLEMENT:
                    settlement(lineNo, value, store, arrivedAt, out);
                    break;
                case SRC_RECHARGE:
                    recharge(lineNo, value, arrivedAt, out);
                    break;
                default:
                    log(lineNo, value, arrivedAt, out);
            }
        } catch (RejectException e) {
            out.clear();
            out.add(reject(source, null, lineNo, e.reason(), arrivedAt));
        } catch (Exception e) {
            // 想定外。例外の文には入力が混じりうるので、種類も文も出さずに退ける。
            out.clear();
            out.add(reject(source, null, lineNo, "INTERNAL_ERROR", arrivedAt));
        }
        return out;
    }

    // --- 利用 ---

    private void usage(String source, String key, Long lineNo, String value, FileCtxStore store, String arrivedAt,
            List<OutRecord> out) throws Exception {
        boolean csv = SRC_USAGE_CSV.equals(source);
        FileCtx ctx = store.get();
        Parsed parsed;
        try {
            parsed = csv ? UsageParsers.parseCsv(value) : UsageParsers.parseFixedWidth(value);
        } catch (RejectException e) {
            boolean dataLine = !e.reason().equals("BAD_HEADER") && !e.reason().equals("BAD_TRAILER");
            if (dataLine) {
                ctx = countArrival(ctx, key, store);
            }
            out.add(reject(source, ctx != null ? ctx.sourceFile : fileFromKey(key), lineNo, e.reason(), arrivedAt));
            return;
        }
        if (parsed instanceof UsageHeader) {
            UsageHeader h = (UsageHeader) parsed;
            FileCtx fresh = new FileCtx();
            fresh.sourceFile = h.file();
            fresh.neToken = masker.host(h.neHost());
            fresh.fileSeq = h.seq();
            fresh.headerSeen = true;
            store.put(fresh);
            out.add(fileEvent(fresh, source, "HEADER", null, null, arrivedAt));
        } else if (parsed instanceof Trailer) {
            Trailer t = (Trailer) parsed;
            FileCtx c = ctx != null ? ctx : headerless(t.file());
            out.add(fileEvent(c, source, "TRAILER", t.declaredCount(), c.arrived, arrivedAt));
            store.clear();
        } else {
            UsageLine u = (UsageLine) parsed;
            ctx = countArrival(ctx, key, store);
            String msisdn10 = Masker.normaliseMsisdn(u.msisdn());
            ObjectNode n = Json.object();
            String subToken = masker.msisdn(u.msisdn());
            n.put("record_id", u.recordId());
            n.put("sub_token", subToken);
            n.put("imsi_token", u.imsi() == null ? null : masker.imsi(u.imsi()));
            n.put("imei_token", u.imei() == null ? null : masker.imei(u.imei()));
            n.put("circle", masker.circleOf(msisdn10));
            n.put("service", u.service());
            n.put("rating_group", u.ratingGroup());
            n.put("unit", UNIT_BY_GROUP.getOrDefault(u.ratingGroup(), UNIT_BY_SERVICE.get(u.service())));
            n.put("start_time", u.startTime().toString());
            n.put("quantity", plain(u.quantity()));
            n.put("cell_token", u.cellId() == null ? null : masker.cell(u.cellId()));
            n.put("cell_cluster", u.cellId() == null ? "C-000" : masker.cellCluster(u.cellId()));
            n.put("tariff_id", u.tariffId());
            n.put("rated_amount", money(u.ratedAmount()));
            n.put("partner_id", u.partnerId());
            n.put("ne_token", ctx.neToken);
            n.put("source_file", ctx.sourceFile);
            if (ctx.fileSeq == null) {
                n.putNull("file_seq");
            } else {
                n.put("file_seq", ctx.fileSeq);
            }
            putLong(n, "line_no", lineNo);
            n.put("format", csv ? "csv" : "fw");
            n.put("arrived_at", arrivedAt);
            String json = Json.write(n);
            guard(json, msisdn10, u.imsi(), u.imei(), u.cellId());
            out.add(new OutRecord(Topics.RA_USAGE, subToken, json));
            if (u.gtIncidentId() != null) {
                // 評価用のラベルは利用記録から切り離す。検知はこのトピックを読まない。
                ObjectNode label = Json.object();
                label.put("record_id", u.recordId());
                label.put("gt_incident_id", u.gtIncidentId());
                out.add(new OutRecord(Topics.EVAL_LABEL, u.recordId(), Json.write(label)));
            }
        }
    }

    private FileCtx countArrival(FileCtx ctx, String key, FileCtxStore store) throws Exception {
        FileCtx c = ctx != null ? ctx : headerless(fileFromKey(key));
        c.arrived++;
        store.put(c);
        return c;
    }

    private static FileCtx headerless(String sourceFile) {
        FileCtx c = new FileCtx();
        c.sourceFile = sourceFile;
        return c;
    }

    /** 利用のキーはファイル名。ファイル名の形をしているときだけ使う。 */
    private static String fileFromKey(String key) {
        return Fields.isFile(key) && key.contains(".") ? key : null;
    }

    // --- 精算 ---

    private void settlement(Long lineNo, String value, FileCtxStore store, String arrivedAt, List<OutRecord> out)
            throws Exception {
        FileCtx ctx = store.get();
        Parsed parsed;
        try {
            parsed = SettlementParser.parse(value);
        } catch (RejectException e) {
            if (!e.reason().equals("BAD_HEADER") && !e.reason().equals("BAD_TRAILER")) {
                ctx = countArrival(ctx, null, store);
            }
            out.add(reject(SRC_SETTLEMENT, ctx != null ? ctx.sourceFile : null, lineNo, e.reason(), arrivedAt));
            return;
        }
        if (parsed instanceof SettlementHeader) {
            SettlementHeader h = (SettlementHeader) parsed;
            FileCtx fresh = new FileCtx();
            fresh.sourceFile = h.file();
            fresh.partnerId = h.partnerId();
            fresh.headerSeen = true;
            store.put(fresh);
            out.add(fileEvent(fresh, SRC_SETTLEMENT, "HEADER", null, null, arrivedAt));
        } else if (parsed instanceof Trailer) {
            Trailer t = (Trailer) parsed;
            FileCtx c = ctx != null ? ctx : headerless(t.file());
            out.add(fileEvent(c, SRC_SETTLEMENT, "TRAILER", t.declaredCount(), c.arrived, arrivedAt));
            store.clear();
        } else {
            SettlementRow r = (SettlementRow) parsed;
            ctx = countArrival(ctx, null, store);
            ObjectNode n = Json.object();
            n.put("partner_id", r.partnerId());
            n.put("usage_date", r.usageDate());
            n.put("service", r.service());
            n.put("rating_group", r.ratingGroup());
            n.put("record_count", r.recordCount());
            n.put("settled_amount", money(r.settledAmount()));
            n.put("source_file", ctx.sourceFile);
            n.put("arrived_at", arrivedAt);
            out.add(new OutRecord(Topics.RA_SETTLEMENT, r.partnerId(), Json.write(n)));
        }
    }

    private static OutRecord fileEvent(FileCtx c, String stream, String kind, Long declared, Long arrived,
            String arrivedAt) {
        ObjectNode n = Json.object();
        n.put("source_file", c.sourceFile);
        n.put("stream", stream);
        n.put("ne_token", c.neToken);
        n.put("partner_id", c.partnerId);
        putLong(n, "file_seq", c.fileSeq);
        n.put("kind", kind);
        putLong(n, "declared_count", declared);
        putLong(n, "arrived_count", arrived);
        n.put("arrived_at", arrivedAt);
        return new OutRecord(Topics.RA_FILE, c.sourceFile, Json.write(n));
    }

    // --- チャージ ---

    private void recharge(Long lineNo, String value, String arrivedAt, List<OutRecord> out) throws RejectException {
        Recharge r = RechargeParser.parse(value);
        String msisdn10 = Masker.normaliseMsisdn(r.msisdn());
        String subToken = masker.msisdn(r.msisdn());
        ObjectNode n = Json.object();
        n.put("recharge_id", r.rechargeId());
        n.put("sub_token", subToken);
        n.put("circle", masker.circleOf(msisdn10));
        n.put("channel", r.channel());
        n.put("amount", money(r.amount()));
        n.put("balance_before", money(r.balanceBefore()));
        n.put("balance_after", money(r.balanceAfter()));
        n.put("ts", r.timestamp().toString());
        n.put("arrived_at", arrivedAt);
        String json = Json.write(n);
        guard(json, msisdn10);
        out.add(new OutRecord(Topics.RA_RECHARGE, subToken, json));
    }

    // --- ログ ---

    private void log(Long lineNo, String value, String arrivedAt, List<OutRecord> out) throws RejectException {
        LogLine l = LogLineParser.parse(value);
        String neToken = masker.host(l.host());
        String netToken = l.ip() == null ? null : masker.ipv4(l.ip());

        // 1. 種類の決まった属性(msisdn、imsi、imei、cell、口座)を、ほかの何よりも先に鍵の名前でトークンにする。
        //    known には「平文 → トークン」を覚え、本文やほかの属性に同じ値が書かれていれば同じトークンに置き換える。
        Map<String, String> typed = new LinkedHashMap<>();
        Map<String, String> known = new LinkedHashMap<>();
        String cellCluster = null;
        for (Map.Entry<String, String> e : l.attrs().entrySet()) {
            String k = e.getKey().toLowerCase(Locale.ROOT);
            String v = e.getValue();
            if (v.isEmpty()) {
                continue;
            }
            String token = null;
            if (k.equals("msisdn") || k.endsWith("_msisdn")) {
                String digits = Masker.normaliseMsisdn(v);
                token = digits != null ? masker.msisdn(v) : Masker.REMOVED;
                if (digits != null) {
                    known.put(digits, token);
                }
            } else if (k.equals("imsi") || k.equals("imei")) {
                String digits = Masker.digitsOf(v);
                token = digits.isEmpty() ? Masker.REMOVED : k.equals("imsi") ? masker.imsi(v) : masker.imei(v);
                known.put(digits, token);
            } else if (k.equals("cell") || k.equals("cell_id")) {
                token = masker.cell(v);
                cellCluster = masker.cellCluster(v);
            } else if (ACCOUNT_KEY.matcher(k).matches()) {
                token = masker.account(v);
            }
            if (token != null) {
                typed.put(e.getKey(), token);
                known.put(v, token);
            }
        }

        ObjectNode n = Json.object();
        n.put("ts", l.ts().toString());
        n.put("ne_token", neToken);
        n.put("net_token", netToken);
        n.put("level", l.level());
        n.put("component", l.component());
        n.put("event", l.event());
        ObjectNode attrs = n.putObject("attrs");
        for (Map.Entry<String, String> e : l.attrs().entrySet()) {
            String t = typed.get(e.getKey());
            attrs.put(e.getKey(), t != null ? t : maskAttr(e.getKey(), e.getValue(), l, neToken, netToken, known));
        }
        if (cellCluster != null && !l.attrs().containsKey("cell_cluster")) {
            attrs.put("cell_cluster", cellCluster);
        }
        String text = l.residue().isEmpty() ? l.message() : l.residue() + " " + l.message();
        n.put("message", masker.scrubText(replaceKnown(replaceOwn(text, l, neToken, netToken), known)));
        n.put("arrived_at", arrivedAt);
        String json = Json.write(n).toLowerCase(Locale.ROOT);
        // 最後の確認には、属性から取った平文も含める
        List<String> clear = new ArrayList<>();
        clear.add(l.host().toLowerCase(Locale.ROOT));
        clear.add(l.ip());
        for (String v : known.keySet()) {
            clear.add(v.toLowerCase(Locale.ROOT));
        }
        guard(json, clear.toArray(new String[0]));
        out.add(new OutRecord(Topics.RA_LOG, neToken, Json.write(n)));
    }

    /** 種類の決まっていない属性の値。秘密は消し、file と record は取り決めどおりそのまま(形が合うときだけ)、ほかは自由文の規則。 */
    private String maskAttr(String key, String value, LogLine l, String neToken, String netToken,
            Map<String, String> known) {
        String k = key.toLowerCase(Locale.ROOT);
        if (SECRET_KEY.matcher(k).find()) {
            return Masker.REMOVED;
        }
        if (k.equals("file") && Fields.isFile(value)) {
            return value;
        }
        if (k.equals("record") && RECORD_REF.matcher(value).matches()) {
            return value;
        }
        return masker.scrubText(replaceKnown(replaceOwn(value, l, neToken, netToken), known));
    }

    /** 属性で分かった平文が文中にあれば、同じトークンに置き換える。長い値から先に。 */
    private static String replaceKnown(String text, Map<String, String> known) {
        if (known.isEmpty()) {
            return text;
        }
        List<String> values = new ArrayList<>(known.keySet());
        values.sort((x, y) -> Integer.compare(y.length(), x.length()));
        String out = text;
        for (String v : values) {
            if (v.length() >= 4) {
                out = Pattern.compile(Pattern.quote(v), Pattern.CASE_INSENSITIVE).matcher(out)
                        .replaceAll(Matcher.quoteReplacement(known.get(v)));
            }
        }
        return out;
    }

    /** この行自身のホスト名と IP が本文や属性に書かれていれば、同じトークンに置き換える。 */
    private static String replaceOwn(String text, LogLine l, String neToken, String netToken) {
        String out = Pattern.compile(Pattern.quote(l.host()), Pattern.CASE_INSENSITIVE).matcher(text)
                .replaceAll(Matcher.quoteReplacement(neToken));
        if (l.ip() != null) {
            out = Pattern.compile("(?<![\\d.])" + Pattern.quote(l.ip()) + "(?![\\d.])").matcher(out)
                    .replaceAll(Matcher.quoteReplacement(netToken));
        }
        return out;
    }

    // --- 共通 ---

    private static OutRecord reject(String source, String sourceFile, Long lineNo, String reason, String arrivedAt) {
        ObjectNode n = Json.object();
        n.put("source", source);
        n.put("source_file", sourceFile);
        putLong(n, "line_no", lineNo);
        n.put("reason", reason);
        n.put("arrived_at", arrivedAt);
        return new OutRecord(Topics.RA_REJECT, source, Json.write(n));
    }

    /**
     * 最後の確認。出そうとしている記録に、この行の平文がそのまま残っていれば退ける。
     * 通常は起きない。欄がずれた行などで、マスクしない欄に平文が入った場合の備え。
     */
    private static void guard(String json, String... clearValues) throws RejectException {
        for (String v : clearValues) {
            if (v != null && v.length() >= 6 && json.contains(v)) {
                throw new RejectException("LEAK_GUARD");
            }
        }
    }

    private static void putLong(ObjectNode n, String field, Long v) {
        if (v == null) {
            n.putNull(field);
        } else {
            n.put(field, v.longValue());
        }
    }

    /** 金額は小数2桁。3桁以上あるときは丸めずにそのまま出す(検査で不一致になる)。 */
    private static BigDecimal money(BigDecimal v) {
        if (v == null) {
            return null;
        }
        return v.scale() <= 2 ? v.setScale(2) : v;
    }

    private static BigDecimal plain(BigDecimal v) {
        BigDecimal s = v.stripTrailingZeros();
        return s.scale() < 0 ? s.setScale(0) : s;
    }
}
