package racopilot.pipeline.intake;

import java.math.BigDecimal;
import racopilot.pipeline.intake.Parsed.Trailer;
import racopilot.pipeline.intake.Parsed.UsageHeader;
import racopilot.pipeline.intake.Parsed.UsageLine;

/**
 * 利用ファイルの行の解析。CSV と固定長。docs/reference/contracts.md 4.1 の桁と並びのとおり。
 * Flink に依存しない。
 */
public final class UsageParsers {
    private UsageParsers() {}

    // --- CSV ---

    public static Parsed parseCsv(String line) throws RejectException {
        if (line == null || line.isEmpty()) {
            throw new RejectException("EMPTY_LINE");
        }
        String[] p = stripEol(line).split(",", -1);
        if (p[0].equals("#HDR")) {
            if (p.length != 5) {
                throw new RejectException("BAD_HEADER");
            }
            return header(p[1], p[2], p[3], p[4]);
        }
        if (p[0].equals("#TRL")) {
            if (p.length != 3) {
                throw new RejectException("BAD_TRAILER");
            }
            return new Trailer(Fields.file(p[1], "BAD_TRAILER"), Fields.count(p[2], "BAD_TRAILER"));
        }
        if (p.length != 13) {
            throw new RejectException("BAD_FIELD_COUNT");
        }
        return usage(p);
    }

    // --- 固定長 ---

    private static final int[] H = {40, 40, 6, 20};
    private static final int[] D = {20, 13, 15, 15, 7, 20, 12, 14, 8, 10, 12, 8, 8};
    private static final int[] T = {40, 8};

    public static Parsed parseFixedWidth(String line) throws RejectException {
        if (line == null || line.isEmpty()) {
            throw new RejectException("EMPTY_LINE");
        }
        String l = stripEol(line);
        switch (l.charAt(0)) {
            case 'H': {
                String[] f = cut(l, H, "BAD_HEADER");
                return header(f[0], f[1], f[2], f[3]);
            }
            case 'T': {
                String[] f = cut(l, T, "BAD_TRAILER");
                return new Trailer(Fields.file(f[0], "BAD_TRAILER"), Fields.count(f[1], "BAD_TRAILER"));
            }
            case 'D':
                return usage(cut(l, D, "BAD_LENGTH"));
            default:
                throw new RejectException("BAD_LINE_TYPE");
        }
    }

    private static String[] cut(String line, int[] widths, String reason) throws RejectException {
        int total = 1;
        for (int w : widths) {
            total += w;
        }
        if (line.length() != total) {
            throw new RejectException(reason);
        }
        String[] out = new String[widths.length];
        int pos = 1;
        for (int i = 0; i < widths.length; i++) {
            out[i] = line.substring(pos, pos + widths[i]).trim();
            pos += widths[i];
        }
        return out;
    }

    /**
     * 退けた利用の行から、読める範囲で拾った欄。どれも読めなければ null の欄になる。
     * msisdn は平文なので、取り込みの中でトークンにするためだけに使い、外には出さない。
     */
    public record RejectHint(String recordId, String msisdn, String eventTime, String partnerId, String usageDate,
            String service, String ratingGroup, BigDecimal ratedAmount) {}

    private static final java.util.regex.Pattern LOOSE_TIME = java.util.regex.Pattern.compile(
            "^(\\d{4})[-/](\\d{2})[-/](\\d{2})(?:[T ](\\d{2}):(\\d{2}):(\\d{2}))?");

    /**
     * 退けた利用の行から、検査の突き合わせに要る欄を、読める範囲で拾う。事業者の課金システムは退けた行も課金し、相手先は
     * 精算に数えるので、拾えないと、残高や精算が合わないように見える(こちらが退けただけなのに)。
     * 拾うのは record_id・番号(トークンにする)・時刻・相手先・利用日・サービス・rating_group・課金額だけ。端末や IMSI は読まない。
     * 欄の数(固定長は長さ)が合わない行は null(欄の位置が分からない)。
     */
    public static RejectHint rejectHint(String line, boolean csv) {
        if (line == null || line.isEmpty()) {
            return null;
        }
        String[] p;
        String l = stripEol(line);
        if (csv) {
            p = l.split(",", -1);
            if (p.length != 13 || p[0].startsWith("#")) {
                return null;
            }
        } else {
            if (l.charAt(0) != 'D') {
                return null;
            }
            try {
                p = cut(l, D, "BAD_LENGTH");
            } catch (RejectException e) {
                return null;
            }
        }
        String recordId = attempt(() -> Fields.recordId(p[0], "BAD_RECORD_ID"));
        String msisdn = racopilot.pipeline.masking.Masker.normaliseMsisdn(p[1]) != null ? p[1] : null;
        String eventTime = null;
        String usageDate = null;
        java.util.regex.Matcher t = LOOSE_TIME.matcher(p[5]);
        if (t.find()) {
            usageDate = t.group(1) + "-" + t.group(2) + "-" + t.group(3);
            if (t.group(4) != null) {
                eventTime = usageDate + "T" + t.group(4) + ":" + t.group(5) + ":" + t.group(6) + "Z";
            }
        }
        String service = attempt(() -> Fields.service(p[4]));
        String ratingGroup = attempt(() -> Fields.ratingGroup(p[10]));
        BigDecimal rated = p[9].isEmpty() ? null : attempt(() -> Fields.money(p[9], "BAD_RATED_AMOUNT"));
        String partnerId = Fields.isCode(p[11]) ? p[11] : null;
        return new RejectHint(recordId, msisdn, eventTime, partnerId, usageDate, service, ratingGroup, rated);
    }

    private interface Read<T> {
        T get() throws RejectException;
    }

    private static <T> T attempt(Read<T> r) {
        try {
            return r.get();
        } catch (RejectException e) {
            return null;
        }
    }

    // --- 共通 ---

    private static UsageHeader header(String file, String host, String seq, String created) throws RejectException {
        return new UsageHeader(Fields.file(file, "BAD_HEADER"), Fields.host(host, "BAD_HEADER"),
                Fields.count(seq, "BAD_HEADER"), Fields.time(created, "BAD_HEADER"));
    }

    private static UsageLine usage(String[] p) throws RejectException {
        String recordId = Fields.recordId(p[0], "BAD_RECORD_ID");
        String msisdn = p[1];
        if (racopilot.pipeline.masking.Masker.normaliseMsisdn(msisdn) == null) {
            throw new RejectException("BAD_MSISDN");
        }
        String imsi = digitsOrEmpty(p[2], 6, 15, "BAD_IMSI");
        String imei = digitsOrEmpty(p[3], 14, 16, "BAD_IMEI");
        String service = Fields.service(p[4]);
        var start = Fields.time(p[5], "BAD_START_TIME");
        BigDecimal quantity = Fields.quantity(p[6]);
        String cellId = p[7].isEmpty() ? null : p[7];
        if (cellId != null && cellId.length() > 32) {
            throw new RejectException("BAD_CELL_ID");
        }
        String tariffId = Fields.code(p[8], "BAD_TARIFF_ID");
        BigDecimal rated = p[9].isEmpty() ? null : Fields.money(p[9], "BAD_RATED_AMOUNT");
        String ratingGroup = Fields.ratingGroup(p[10]);
        String partnerId = p[11].isEmpty() ? null : Fields.code(p[11], "BAD_PARTNER_ID");
        String gt = p[12].isEmpty() ? null : p[12];
        if (gt != null && !Fields.isCode(gt)) {
            throw new RejectException("BAD_LABEL");
        }
        return new UsageLine(recordId, msisdn, imsi, imei, service, start, quantity, cellId, tariffId, rated,
                ratingGroup, partnerId, gt);
    }

    /** 数字だけにして桁数を確かめる。空は null。 */
    private static String digitsOrEmpty(String raw, int min, int max, String reason) throws RejectException {
        if (raw.isEmpty()) {
            return null;
        }
        String d = racopilot.pipeline.masking.Masker.digitsOf(raw);
        if (d.length() < min || d.length() > max || raw.length() > max + 6) {
            throw new RejectException(reason);
        }
        return d;
    }

    static String stripEol(String line) {
        int end = line.length();
        while (end > 0 && (line.charAt(end - 1) == '\n' || line.charAt(end - 1) == '\r')) {
            end--;
        }
        return line.substring(0, end);
    }
}
