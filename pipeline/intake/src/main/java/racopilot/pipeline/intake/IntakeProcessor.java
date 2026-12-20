package racopilot.pipeline.intake;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import com.fasterxml.jackson.databind.JsonNode;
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
    /** マスクせずに通す ID とファイル名の欄。形が合い、識別子に見えないものだけを通す。 */
    private static final Set<String> OPAQUE_FIELDS = Set.of("record_id", "recharge_id", "source_file", "file", "record");
    public static final long DEFAULT_MAX_CLOCK_AHEAD_MS = 300_000L;

    private final Masker masker;
    private final long maxAheadMs;

    public IntakeProcessor(Masker masker) {
        this(masker, DEFAULT_MAX_CLOCK_AHEAD_MS);
    }

    public IntakeProcessor(Masker masker, long maxClockAheadMs) {
        this.masker = masker;
        this.maxAheadMs = maxClockAheadMs;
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
        return process(topic, key, lineNo, value, store, nowMs, -1);
    }

    /**
     * landedMs: 事業者側で着地した時刻(Kafka の記録の時刻)。届いた時刻にはこれを使う。
     * 無い(負)か、こちらの時計より先(許す先行きを超える)なら、処理した時刻を使う。
     */
    public List<OutRecord> process(String topic, String key, Long lineNo, String value, FileCtxStore store, long nowMs,
            long landedMs) {
        List<OutRecord> out = new ArrayList<>(2);
        String source = sourceOf(topic);
        long arrivedMs = landedMs >= 0 && landedMs <= nowMs + maxAheadMs ? landedMs : nowMs;
        String arrivedAt = Json.iso(arrivedMs);
        if (source == null) {
            return out;
        }
        try {
            switch (source) {
                case SRC_USAGE_CSV:
                case SRC_USAGE_FW:
                    usage(source, key, lineNo, value, store, arrivedAt, nowMs, out);
                    break;
                case SRC_SETTLEMENT:
                    settlement(lineNo, value, store, arrivedAt, out);
                    break;
                case SRC_RECHARGE:
                    recharge(lineNo, value, arrivedAt, nowMs, out);
                    break;
                default:
                    log(lineNo, value, arrivedAt, nowMs, out);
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
            long nowMs, List<OutRecord> out) throws Exception {
        boolean csv = SRC_USAGE_CSV.equals(source);
        FileCtx ctx = store.get();
        Parsed parsed;
        try {
            parsed = csv ? UsageParsers.parseCsv(value) : UsageParsers.parseFixedWidth(value);
            validateUsage(parsed, ctx, nowMs);
        } catch (RejectException e) {
            boolean dataLine = !e.reason().equals("BAD_HEADER") && !e.reason().equals("BAD_TRAILER");
            if (dataLine) {
                ctx = countArrival(ctx, key, store);
            }
            // 退けた行が相手先の記録なら、精算の突き合わせに要る欄を付ける(相手先は退けた行も精算に数えるため)
            out.add(reject(source, ctx != null ? ctx.sourceFile : fileFromKey(key), lineNo, e.reason(), arrivedAt,
                    dataLine ? UsageParsers.rejectHint(value, csv) : null, ctx != null ? ctx.neToken : null));
            return;
        }
        if (parsed instanceof UsageHeader) {
            UsageHeader h = (UsageHeader) parsed;
            FileCtx fresh = new FileCtx();
            fresh.sourceFile = h.file();
            fresh.neToken = masker.host(h.neHost());
            fresh.fileSeq = h.seq();
            fresh.headerSeen = true;
            fresh.createdMs = h.createdUtc().toEpochMilli();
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
            out.add(checked(Topics.RA_USAGE, subToken, n));
            if (u.gtIncidentId() != null) {
                // 評価用のラベルは利用記録から切り離す。検知はこのトピックを読まない。
                ObjectNode label = Json.object();
                label.put("record_id", u.recordId());
                label.put("gt_incident_id", u.gtIncidentId());
                out.add(checked(Topics.EVAL_LABEL, u.recordId(), label));
            }
        }
    }

    /**
     * 解析のあとの検証。ID とファイル名は識別子に見えないこと。時刻は先の日付でないこと。
     * 利用の開始時刻は、それを運ぶファイルの作成時刻より後にはならない(ファイルの中身から決まる上限)。
     * 先頭行の無いファイルと、ファイルの作成時刻そのものは、届いた時刻 + 時計のずれの幅を上限にする。
     */
    private void validateUsage(Parsed parsed, FileCtx ctx, long nowMs) throws RejectException {
        if (parsed instanceof UsageHeader) {
            UsageHeader h = (UsageHeader) parsed;
            if (!masker.isOpaqueId(h.file())) {
                throw new RejectException("BAD_HEADER");
            }
            if (h.createdUtc().toEpochMilli() > nowMs + maxAheadMs) {
                throw new RejectException("BAD_HEADER");
            }
        } else if (parsed instanceof Trailer) {
            if (!masker.isOpaqueId(((Trailer) parsed).file())) {
                throw new RejectException("BAD_TRAILER");
            }
        } else {
            UsageLine u = (UsageLine) parsed;
            if (!masker.isOpaqueId(u.recordId())) {
                throw new RejectException("BAD_RECORD_ID");
            }
            long start = u.startTime().toEpochMilli();
            long limit = nowMs + maxAheadMs;
            if (ctx != null && ctx.createdMs != null) {
                limit = Math.min(limit, ctx.createdMs);
            }
            if (start > limit) {
                throw new RejectException("EVENT_TIME_IN_FUTURE");
            }
        }
    }

    private FileCtx countArrival(FileCtx ctx, String key, FileCtxStore store) throws Exception {
        FileCtx c = ctx != null ? ctx : headerless(fileFromKey(key));
        c.arrived++;
        store.put(c);
        return c;
    }

    private FileCtx headerless(String sourceFile) {
        FileCtx c = new FileCtx();
        c.sourceFile = sourceFile;
        return c;
    }

    /** 利用のキーはファイル名。ファイル名の形をしているときだけ使う。 */
    private String fileFromKey(String key) {
        return Fields.isFile(key) && key.contains(".") && masker.isOpaqueId(key) ? key : null;
    }

    // --- 精算 ---

    private void settlement(Long lineNo, String value, FileCtxStore store, String arrivedAt, List<OutRecord> out)
            throws Exception {
        FileCtx ctx = store.get();
        Parsed parsed;
        try {
            parsed = SettlementParser.parse(value);
            if (parsed instanceof SettlementHeader && !masker.isOpaqueId(((SettlementHeader) parsed).file())) {
                throw new RejectException("BAD_HEADER");
            }
            if (parsed instanceof Trailer && !masker.isOpaqueId(((Trailer) parsed).file())) {
                throw new RejectException("BAD_TRAILER");
            }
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
            putLong(n, "line_no", lineNo);
            n.put("arrived_at", arrivedAt);
            out.add(checked(Topics.RA_SETTLEMENT, r.partnerId(), n));
        }
    }

    private OutRecord fileEvent(FileCtx c, String stream, String kind, Long declared, Long arrived,
            String arrivedAt) throws RejectException {
        ObjectNode n = Json.object();
        n.put("source_file", c.sourceFile);
        n.put("stream", stream);
        n.put("ne_token", c.neToken);
        n.put("partner_id", c.partnerId);
        putLong(n, "file_seq", c.fileSeq);
        n.put("kind", kind);
        putLong(n, "declared_count", declared);
        putLong(n, "arrived_count", arrived);
        // 先頭行の作成時刻(精算のファイルと、先頭行の無いファイルには無い)。程度側が「作られてから届くまで」を見る
        n.put("created_at", c.createdMs != null ? Json.iso(c.createdMs) : null);
        n.put("arrived_at", arrivedAt);
        return checked(Topics.RA_FILE, c.sourceFile, n);
    }

    // --- チャージ ---

    private void recharge(Long lineNo, String value, String arrivedAt, long nowMs, List<OutRecord> out)
            throws RejectException {
        Recharge r = RechargeParser.parse(value);
        if (!masker.isOpaqueId(r.rechargeId())) {
            throw new RejectException("BAD_RECHARGE_ID");
        }
        if (r.timestamp().toEpochMilli() > nowMs + maxAheadMs) {
            throw new RejectException("EVENT_TIME_IN_FUTURE");
        }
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
        out.add(checked(Topics.RA_RECHARGE, subToken, n));
    }

    // --- ログ ---

    private void log(Long lineNo, String value, String arrivedAt, long nowMs, List<OutRecord> out)
            throws RejectException {
        LogLine l = LogLineParser.parse(value);
        if (l.ts().toEpochMilli() > nowMs + maxAheadMs) {
            throw new RejectException("EVENT_TIME_IN_FUTURE");
        }
        String neToken = masker.host(l.host());
        String netToken = l.ip() == null ? null : masker.ipv4(l.ip());

        // 1. 種類の決まった属性を、ほかの何よりも先にキーの名前でトークンにする。
        //    キーの名前に msisdn / imsi / imei / cell / account(acct)を含むものが対象(target_cell、a_msisdn など)。
        //    known には「平文 → トークン」を覚え、本文やほかの属性に同じ値が書かれていれば同じトークンに置き換える。
        Map<String, String> typed = new LinkedHashMap<>();
        Map<String, String> known = new LinkedHashMap<>();
        String cellCluster = null;
        for (Map.Entry<String, String> e : l.attrs().entrySet()) {
            String k = e.getKey().toLowerCase(Locale.ROOT);
            String v = e.getValue();
            if (v.isEmpty() || SECRET_KEY.matcher(k).find()) {
                continue;
            }
            String token = null;
            if (k.contains("msisdn")) {
                String digits = Masker.normaliseMsisdn(v);
                token = digits != null ? masker.msisdn(v) : Masker.REMOVED;
                if (digits != null) {
                    known.put(digits, token);
                }
            } else if (k.contains("imsi") || k.contains("imei")) {
                String digits = Masker.digitsOf(v);
                token = digits.isEmpty() ? Masker.REMOVED : k.contains("imsi") ? masker.imsi(v) : masker.imei(v);
                if (!digits.isEmpty()) {
                    known.put(digits, token);
                }
            } else if (k.contains("cell") && !k.equals("cell_cluster")) {
                token = masker.cell(v);
                if (k.equals("cell") || k.equals("cell_id")) {
                    cellCluster = masker.cellCluster(v);
                }
            } else if (k.contains("account") || k.contains("acct")) {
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
            // キーの名前にも平文が入りうる(msisdn_9820012345=…)。名前も自由文の規則にかける。
            String name = masker.scrubText(replaceKnown(e.getKey(), known));
            attrs.put(name, t != null ? t : maskAttr(e.getKey(), e.getValue(), l, neToken, netToken, known));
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
        out.add(checked(Topics.RA_LOG, neToken, n));
    }

    /** 種類の決まっていない属性の値。秘密は消し、file と record は形が合い識別子に見えないときだけそのまま、ほかは自由文の規則。 */
    private String maskAttr(String key, String value, LogLine l, String neToken, String netToken,
            Map<String, String> known) {
        String k = key.toLowerCase(Locale.ROOT);
        if (SECRET_KEY.matcher(k).find()) {
            return Masker.REMOVED;
        }
        String replaced = replaceKnown(replaceOwn(value, l, neToken, netToken), known);
        if (k.equals("file") || k.equals("record")) {
            return masker.scrubOpaque(replaced);
        }
        return masker.scrubText(replaced);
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

    private OutRecord reject(String source, String sourceFile, Long lineNo, String reason, String arrivedAt) {
        return reject(source, sourceFile, lineNo, reason, arrivedAt, null, null);
    }

    /**
     * hint: 退けた利用の行から拾った欄(無ければ null)。検査が、退けた行の課金を残高と精算の突き合わせに入れるために使う
     * (docs/reference/contracts.md の ra.reject)。番号はトークンにして出す。
     */
    private OutRecord reject(String source, String sourceFile, Long lineNo, String reason, String arrivedAt,
            UsageParsers.RejectHint hint, String neToken) {
        ObjectNode n = Json.object();
        n.put("source", source);
        n.put("source_file", sourceFile != null && masker.isOpaqueId(sourceFile) ? sourceFile : null);
        putLong(n, "line_no", lineNo);
        n.put("reason", reason);
        n.put("arrived_at", arrivedAt);
        n.put("ne_token", neToken);     // ファイルを出した装置(トークン)。アラームは装置ごとにまとめる
        if (hint != null) {
            if (hint.recordId() != null && masker.isOpaqueId(hint.recordId())) {
                n.put("record_id", hint.recordId());
            }
            if (hint.msisdn() != null) {
                n.put("sub_token", masker.msisdn(hint.msisdn()));
            }
            // 退けた行は欄がずれていることがある。番号などに見える値は出さない(欄ごと null。退けた記録そのものは出す)
            n.put("event_time", hintValue(hint.eventTime()));
            String partner = hintValue(hint.partnerId());
            n.put("partner_id", partner != null && !masker.looksLikeIdentifier(partner) ? partner : null);
            n.put("usage_date", hintValue(hint.usageDate()));
            n.put("service", hintValue(hint.service()));
            n.put("rating_group", hintValue(hint.ratingGroup()));
            n.put("rated_amount", hint.ratedAmount() == null ? null : hintValue(hint.ratedAmount().toPlainString()));
        }
        return new OutRecord(Topics.RA_REJECT, source, Json.write(n));
    }

    /** 退けた行から拾った値。自由文の規則にかけても変わらなければ(平文の番号などが無ければ)そのまま、そうでなければ null。 */
    private String hintValue(String v) {
        return v != null && masker.isClean(v) ? v : null;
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

    /** 出力の欄の種類。確かめ方は種類で決める(checked)。 */
    private enum Kind {
        /** こちらが作った値(定数、参照表の値、こちらで書いた時刻・日付)。入力の文字は入らない。 */
        OURS,
        /** 読むときに、通してよい ID の形(Masker.isOpaqueId)を確かめた値。同じ確かめをもう一度はしない。 */
        OPAQUE_ID,
        /** マスクが作ったトークン。その形であること。 */
        TOKEN,
        /** 読むときに決まった形(Fields)を確かめたコード。数字・点・@ を含むときだけ、識別子に見えないこと。 */
        CODE,
        /** 自由文(ログの本文と属性)。自由文の規則にかけても変わらないこと。 */
        FREE
    }

    /** 出力の欄の名前 → 種類。ここに無い欄は FREE として確かめる(新しい欄を足しても、確かめが緩まない)。 */
    private static final Map<String, Kind> KINDS = Map.ofEntries(
            Map.entry("unit", Kind.OURS), Map.entry("format", Kind.OURS), Map.entry("stream", Kind.OURS),
            Map.entry("kind", Kind.OURS), Map.entry("circle", Kind.OURS), Map.entry("cell_cluster", Kind.OURS),
            Map.entry("start_time", Kind.OURS), Map.entry("ts", Kind.OURS), Map.entry("arrived_at", Kind.OURS),
            Map.entry("created_at", Kind.OURS), Map.entry("usage_date", Kind.OURS),
            Map.entry("record_id", Kind.OPAQUE_ID), Map.entry("recharge_id", Kind.OPAQUE_ID),
            Map.entry("source_file", Kind.OPAQUE_ID),
            Map.entry("sub_token", Kind.TOKEN), Map.entry("imsi_token", Kind.TOKEN), Map.entry("imei_token", Kind.TOKEN),
            Map.entry("cell_token", Kind.TOKEN), Map.entry("ne_token", Kind.TOKEN), Map.entry("net_token", Kind.TOKEN),
            Map.entry("service", Kind.CODE), Map.entry("rating_group", Kind.CODE), Map.entry("tariff_id", Kind.CODE),
            Map.entry("partner_id", Kind.CODE), Map.entry("channel", Kind.CODE), Map.entry("gt_incident_id", Kind.CODE),
            Map.entry("level", Kind.CODE), Map.entry("component", Kind.CODE), Map.entry("event", Kind.CODE));

    /**
     * 出力する記録すべてに共通の確認。欄の種類(KINDS)ごとに確かめる。
     * <ul>
     * <li>こちらが作った値と、読むときに ID の形を確かめた値は、そのまま。
     * <li>トークンの欄は、マスクが作る形であること。
     * <li>コードの欄は、数字・点・@ を含むなら識別子(数字だけの値、IP、ホスト名、セル ID、メール)に見えないこと。
     * <li>自由文の欄(ログの本文、属性の名前と値)と、KINDS に無い欄は、自由文の規則にかけても変わらないこと。
     *     属性の file と record は、形が合い識別子に見えないこと。
     * <li>数値は整数部が10桁未満であること(欄がずれて電話番号が数値の欄に入った場合の備え)。
     * </ul>
     * 1つでも合わなければ、その行を LEAK_GUARD で退ける。その行の平文の識別子がそのまま残っていないかは、
     * これとは別に guard で見る。
     */
    private OutRecord checked(String topic, String key, ObjectNode n) throws RejectException {
        if (key != null && !(Masker.isToken(key) || masker.isOpaqueId(key))) {
            throw new RejectException("LEAK_GUARD");
        }
        java.util.Iterator<Map.Entry<String, JsonNode>> it = n.fields();
        while (it.hasNext()) {
            Map.Entry<String, JsonNode> e = it.next();
            JsonNode v = e.getValue();
            if (v == null || v.isNull() || v.isBoolean()) {
                continue;
            }
            if (v.isNumber()) {
                checkNumber(v);
                continue;
            }
            Kind kind = v.isTextual() ? KINDS.getOrDefault(e.getKey(), Kind.FREE) : Kind.FREE;
            String text = v.isTextual() ? v.asText() : null;
            boolean ok;
            switch (kind) {
                case OURS:
                case OPAQUE_ID:
                    ok = true;
                    break;
                case TOKEN:
                    ok = Masker.isToken(text) || Masker.REMOVED.equals(text);
                    break;
                case CODE:
                    ok = !mayBeIdentifier(text) || !masker.looksLikeIdentifier(text);
                    break;
                default:
                    checkFree(e.getKey(), v);
                    ok = true;
            }
            if (!ok) {
                throw new RejectException("LEAK_GUARD");
            }
        }
        return new OutRecord(topic, key, Json.write(n));
    }

    /** 数字・点・@ のどれも含まない値は、電話番号・IMSI・IP・ホスト名・セル ID・メールのどれにもなりえない。 */
    private static boolean mayBeIdentifier(String v) {
        for (int i = 0; i < v.length(); i++) {
            char c = v.charAt(i);
            if ((c >= '0' && c <= '9') || c == '.' || c == '@') {
                return true;
            }
        }
        return false;
    }

    private static void checkNumber(JsonNode node) throws RejectException {
        if (node.decimalValue().abs().precision() - node.decimalValue().scale() >= 10) {
            throw new RejectException("LEAK_GUARD");
        }
    }

    /** 自由文の欄。欄の名前(属性の名前)も値も、自由文の規則にかけても変わらないこと。 */
    private void checkFree(String field, JsonNode node) throws RejectException {
        if (node == null || node.isNull() || node.isBoolean()) {
            return;
        }
        if (node.isObject()) {
            java.util.Iterator<Map.Entry<String, JsonNode>> it = node.fields();
            while (it.hasNext()) {
                Map.Entry<String, JsonNode> e = it.next();
                if (!masker.isClean(e.getKey())) {
                    throw new RejectException("LEAK_GUARD");
                }
                checkFree(e.getKey(), e.getValue());
            }
        } else if (node.isArray()) {
            for (JsonNode child : node) {
                checkFree(field, child);
            }
        } else if (node.isNumber()) {
            checkNumber(node);
        } else {
            String v = node.asText();
            boolean ok = OPAQUE_FIELDS.contains(field)
                    ? !masker.looksLikeIdentifier(v) && (masker.isOpaqueId(v) || masker.isClean(v))
                    : masker.isClean(v);
            if (!ok) {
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
