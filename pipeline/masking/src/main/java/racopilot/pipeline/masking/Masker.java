package racopilot.pipeline.masking;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.function.Function;
import java.util.regex.MatchResult;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * マスク。docs/contracts.md 3章の規則そのもの。
 * services/src/racopilot/masking.py と同じ結果になること(テストベクタで確かめる)。
 * このクラスを使ってよいのは clear zone(intake)だけ。
 */
public final class Masker {
    public static final String REMOVED = "[REMOVED]";
    private static final char SEP = 0x1F;
    private static final char[] B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".toCharArray();

    private final Mac mac;
    private final RefTables ref;

    public Masker(byte[] key, RefTables ref) {
        try {
            this.mac = Mac.getInstance("HmacSHA256");
            this.mac.init(new SecretKeySpec(key, "HmacSHA256"));
        } catch (Exception e) {
            throw new IllegalStateException("HMAC-SHA256 を初期化できない");
        }
        this.ref = ref;
    }

    /** 鍵ファイルを読む。前後の空白と改行は除く。値は例外に出さない。 */
    public static byte[] readKey(Path file) throws IOException {
        byte[] raw = Files.readAllBytes(file);
        int from = 0;
        int to = raw.length;
        while (from < to && isSpace(raw[from])) {
            from++;
        }
        while (to > from && isSpace(raw[to - 1])) {
            to--;
        }
        if (to - from < 16) {
            throw new IOException("マスク用の鍵が短すぎる");
        }
        byte[] key = new byte[to - from];
        System.arraycopy(raw, from, key, 0, key.length);
        return key;
    }

    private static boolean isSpace(byte b) {
        return b == ' ' || b == '\n' || b == '\r' || b == '\t' || b == 0x0B || b == 0x0C;
    }

    // --- h ---

    public String h(String domain, String value) {
        return h(domain, value, 12);
    }

    /** BASE32(HMAC_SHA256(key, domain + 0x1F + value)) の先頭 n 文字。 */
    public synchronized String h(String domain, String value, int n) {
        byte[] digest = mac.doFinal((domain + SEP + value).getBytes(StandardCharsets.UTF_8));
        StringBuilder sb = new StringBuilder(n);
        int buffer = 0;
        int bits = 0;
        for (int i = 0; i < digest.length && sb.length() < n; i++) {
            buffer = (buffer << 8) | (digest[i] & 0xFF);
            bits += 8;
            while (bits >= 5 && sb.length() < n) {
                sb.append(B32[(buffer >> (bits - 5)) & 0x1F]);
                bits -= 5;
            }
        }
        return sb.toString();
    }

    // --- 種類ごと ---

    /** 数字だけにし、先頭の 91 か 0 を除いて10桁。10桁にならなければ null。 */
    public static String normaliseMsisdn(String raw) {
        String digits = digitsOf(raw);
        if (digits.length() == 12 && digits.startsWith("91")) {
            digits = digits.substring(2);
        } else if (digits.length() == 11 && digits.startsWith("0")) {
            digits = digits.substring(1);
        }
        return digits.length() == 10 ? digits : null;
    }

    public String circleOf(String msisdn10) {
        return ref.circleOf(msisdn10);
    }

    /** MSISDN のトークン。正規化できなければ null。 */
    public String msisdn(String raw) {
        return msisdn(raw, null);
    }

    public String msisdn(String raw, String circle) {
        String digits = normaliseMsisdn(raw);
        if (digits == null) {
            return null;
        }
        String c = circle != null ? circle : ref.circleOf(digits);
        return digits.substring(0, 2) + "XX-" + c + "-SUB_" + h("msisdn", digits);
    }

    public String imsi(String raw) {
        return "IMSI_" + h("imsi", digitsOf(raw));
    }

    public String imei(String raw) {
        return "IMEI_" + h("imei", digitsOf(raw));
    }

    public String account(String raw) {
        return "ACC_" + h("account", raw);
    }

    public String cell(String raw) {
        return "CELL_" + h("cell", raw);
    }

    public String cellCluster(String raw) {
        return ref.clusterOf(raw);
    }

    public String host(String raw) {
        return "NE_" + h("ne", raw.toLowerCase(java.util.Locale.ROOT));
    }

    public String ipv4(String raw) {
        int last = raw.lastIndexOf('.');
        String subnet = last < 0 ? raw : raw.substring(0, last);
        return "NET_" + h("subnet", subnet, 8) + "." + h("host", raw, 4);
    }

    public static String digitsOf(String raw) {
        return raw == null ? "" : NON_DIGIT.matcher(raw).replaceAll("");
    }

    // --- 自由文 ---
    // Python 側(Unicode の \w \d \b)と同じ振る舞いにするため UNICODE_CHARACTER_CLASS を付ける。

    private static final int U = Pattern.UNICODE_CHARACTER_CLASS;
    private static final int UI = U | Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE;
    private static final Pattern NON_DIGIT = Pattern.compile("\\D", U);
    private static final Pattern SECRET =
            Pattern.compile("\\b(api[_-]?key|password|passwd|secret|token)\\s*[=:]\\s*(\"[^\"]*\"|\\S+)", UI);
    private static final Pattern BEARER = Pattern.compile("(authorization\\s*:\\s*bearer)\\s+\\S+", UI);
    private static final Pattern EMAIL = Pattern.compile("[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}", U);
    private static final Pattern IPV4 = Pattern.compile("\\b(?:\\d{1,3}\\.){3}\\d{1,3}\\b", U);
    private static final Pattern HOST =
            Pattern.compile("\\b[a-z0-9][a-z0-9-]*(?:\\.[a-z0-9-]+)*\\.opnet\\.example\\b", UI);
    private static final Pattern PAN = Pattern.compile("\\b[A-Z]{5}[0-9]{4}[A-Z]\\b", U);
    private static final Pattern DIGITS = Pattern.compile("(?<![\\w.])\\+?\\d[\\d \\-]{8,}\\d(?![\\w])", U);

    /**
     * 自由文から平文を消す。ログの本文と属性の値に使う。
     * 秘密は [REMOVED]、メールは [REMOVED]、ホスト名と IPv4 はトークン、
     * PAN 形式と12桁(Aadhaar)は [REMOVED]、10桁以上の数字の並びはトークンか [REMOVED]。
     */
    public String scrubText(String text) {
        if (text == null) {
            return null;
        }
        String out = replace(SECRET, text, m -> m.group(1) + "=" + REMOVED);
        out = replace(BEARER, out, m -> m.group(1) + " " + REMOVED);
        out = replace(EMAIL, out, m -> REMOVED);
        out = replace(HOST, out, m -> host(m.group()));
        out = replace(IPV4, out, m -> ipv4(m.group()));
        out = replace(PAN, out, m -> REMOVED);
        out = replace(DIGITS, out, m -> scrubDigits(m.group()));
        return out;
    }

    private String scrubDigits(String matched) {
        String raw = digitsOf(matched);
        int n = raw.length();
        if (n < 10) {
            return matched;
        }
        String token = (n >= 10 && n <= 12 && normaliseMsisdn(raw) != null) ? msisdn(raw) : null;
        if (token != null) {
            // 10桁、0 始まりの11桁、91 始まりの12桁は電話番号として扱う
            return token;
        }
        if (n == 15) {
            return imsi(raw);
        }
        return REMOVED;
    }

    private static String replace(Pattern p, String in, Function<MatchResult, String> f) {
        Matcher m = p.matcher(in);
        return m.replaceAll(r -> Matcher.quoteReplacement(f.apply(r)));
    }
}
