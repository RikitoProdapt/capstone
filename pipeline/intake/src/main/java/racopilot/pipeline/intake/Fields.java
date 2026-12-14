package racopilot.pipeline.intake;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * 項目の検証。マスクしないで通す項目(record_id、tariff_id など)は、形が合うものだけを通す。
 * 形が合わなければ行ごと退ける。ずれた行で電話番号が別の欄に入っても、下流に出さないため。
 */
final class Fields {
    private Fields() {}

    static final Set<String> SERVICES = Set.of("voice", "sms", "data", "roaming");
    static final Set<String> CHANNELS = Set.of("retail", "wallet", "partner");

    private static final Pattern RECORD_ID = Pattern.compile("[A-Za-z0-9][A-Za-z0-9_.:-]{0,39}");
    private static final Pattern FILE = Pattern.compile("[A-Za-z0-9][A-Za-z0-9_.-]{0,79}");
    private static final Pattern HOST = Pattern.compile(
            "(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*");
    private static final Pattern CODE = Pattern.compile("[A-Za-z0-9][A-Za-z0-9_.-]{0,31}");
    private static final Pattern PHONE_LIKE = Pattern.compile("\\+?\\d{10,}");
    private static final Pattern RATING_GROUP = Pattern.compile("[a-z][a-z0-9-]{0,23}");
    private static final Pattern MONEY = Pattern.compile("-?\\d{1,12}(?:\\.\\d{1,4})?");
    private static final Pattern QUANTITY = Pattern.compile("\\d{1,15}(?:\\.\\d{1,6})?");
    private static final Pattern COUNT = Pattern.compile("\\d{1,12}");
    private static final Pattern TIME = Pattern.compile("\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d{1,9})?Z");
    private static final Pattern IPV4 = Pattern.compile(
            "(?:(?:25[0-5]|2[0-4]\\d|1?\\d?\\d)\\.){3}(?:25[0-5]|2[0-4]\\d|1?\\d?\\d)");

    static String recordId(String v, String reason) throws RejectException {
        return match(RECORD_ID, v, reason);
    }

    static String file(String v, String reason) throws RejectException {
        return match(FILE, v, reason);
    }

    static boolean isFile(String v) {
        return v != null && FILE.matcher(v).matches();
    }

    static String host(String v, String reason) throws RejectException {
        return match(HOST, v, reason);
    }

    static String ipv4(String v, String reason) throws RejectException {
        return match(IPV4, v, reason);
    }

    /** tariff_id や partner_id。電話番号のように見える値は通さない。 */
    static String code(String v, String reason) throws RejectException {
        String s = match(CODE, v, reason);
        if (PHONE_LIKE.matcher(s).matches()) {
            throw new RejectException(reason);
        }
        return s;
    }

    static boolean isCode(String v) {
        return v != null && CODE.matcher(v).matches() && !PHONE_LIKE.matcher(v).matches();
    }

    static String ratingGroup(String v) throws RejectException {
        return match(RATING_GROUP, v, "BAD_RATING_GROUP");
    }

    static String service(String v) throws RejectException {
        if (v == null || !SERVICES.contains(v)) {
            throw new RejectException("BAD_SERVICE");
        }
        return v;
    }

    static BigDecimal money(String v, String reason) throws RejectException {
        return new BigDecimal(match(MONEY, v, reason));
    }

    static BigDecimal quantity(String v) throws RejectException {
        return new BigDecimal(match(QUANTITY, v, "BAD_QUANTITY"));
    }

    static long count(String v, String reason) throws RejectException {
        return Long.parseLong(match(COUNT, v, reason));
    }

    static Instant time(String v, String reason) throws RejectException {
        match(TIME, v, reason);
        try {
            return Instant.parse(v);
        } catch (Exception e) {
            throw new RejectException(reason);
        }
    }

    /** YYYY-MM-DD か YYYYMMDD。YYYY-MM-DD にそろえて返す。 */
    static String date(String v, String reason) throws RejectException {
        if (v == null) {
            throw new RejectException(reason);
        }
        try {
            LocalDate d = v.length() == 8 ? LocalDate.parse(v, DateTimeFormatter.BASIC_ISO_DATE) : LocalDate.parse(v);
            return d.toString();
        } catch (Exception e) {
            throw new RejectException(reason);
        }
    }

    private static String match(Pattern p, String v, String reason) throws RejectException {
        if (v == null || !p.matcher(v).matches()) {
            throw new RejectException(reason);
        }
        return v;
    }
}
