package racopilot.pipeline.masking;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Set;
import java.util.function.Function;
import java.util.regex.MatchResult;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * マスク。docs/reference/contracts.md 3章の規則そのもの。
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

    private static final Pattern TOKEN_VALUE = Pattern.compile(
            "(?:\\d{2}XX-[A-Za-z0-9_-]{1,32}-SUB|IMSI|IMEI|ACC|CELL|NE)_[A-Z2-7]{12}|NET_[A-Z2-7]{8}\\.[A-Z2-7]{4}");

    /** このクラスが作るトークンの形そのものか(msisdn、imsi、imei、account、cell、host、ipv4 の出力)。 */
    public static boolean isToken(String v) {
        return v != null && TOKEN_VALUE.matcher(v).matches();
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
    // 秘密。キーの名前に前置き・後置きが付いていても拾う(client_secret、access_token、db_password)。
    private static final Pattern SECRET = Pattern.compile(
            "([A-Za-z0-9_.-]*(?:api[_-]?key|password|passwd|pwd|secret|token|credential)[A-Za-z0-9_.-]*)"
                    + "\\s*[=:]\\s*(?!\\[REMOVED\\])(\"[^\"]*\"|\\S+)", UI);
    private static final Pattern AUTH = Pattern.compile(
            "(authorization\\s*[:=]\\s*\"?(?:(?:basic|bearer|digest|negotiate)\\s+)?+)(?!\\[REMOVED\\])[^\\s\"]+", UI);
    private static final Pattern BARE_AUTH =
            Pattern.compile("\\b(bearer|basic)\\s+(?!\\[REMOVED\\])[A-Za-z0-9._~+/=-]{16,}", UI);
    private static final Pattern EMAIL = Pattern.compile("[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}", U);
    private static final Pattern IPV4 = Pattern.compile("(?<![\\d.])(?:\\d{1,3}\\.){3}\\d{1,3}(?![\\d.])", U);
    private static final Pattern HOST_LIKE =
            Pattern.compile("(?<![A-Za-z0-9_.-])[A-Za-z0-9][A-Za-z0-9-]*(?:\\.[A-Za-z0-9-]+)+", U);
    private static final Pattern PAN = Pattern.compile("(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])", U);
    /** OpenAI 形式の API キー(前に名前が付いていなくても)。 */
    private static final Pattern SK_KEY = Pattern.compile("\\bsk-[A-Za-z0-9_-]{16,}", U);
    /** 緯度経度の組(19.07601, 72.87765)と、語の付いた緯度・経度(lat=19.07601)。位置は自由文に残さない。 */
    private static final Pattern COORDS =
            Pattern.compile("(?<![\\d.])-?\\d{1,2}\\.\\d{4,}\\s*,\\s*-?\\d{1,3}\\.\\d{4,}(?![\\d])", U);
    private static final Pattern COORD_KEY =
            Pattern.compile("((?<![A-Za-z])(?:lat|latitude|lon|lng|longitude)\\s*[=:]\\s*)-?\\d{1,3}\\.\\d{3,}", UI);
    /** 身分証の番号(voter ID、passport、運転免許)。語は残し、番号を消す。 */
    private static final Pattern ID_DOC = Pattern.compile(
            "((?<![A-Za-z])(?:voter\\s*id|epic|passport|driving\\s*licen[cs]e|licen[cs]e|dl)\\s*"
                    + "(?:(?:no|number|card)\\.?\\s*)?(?:is\\s+)?[:#\\-]?\\s*)[A-Za-z]{1,3}[0-9A-Za-z\\-]{5,18}[0-9]", UI);
    /** このクラスが作るトークン。数字の並びを探すときに、トークンの中身を数字と見なさないために使う。 */
    private static final String TOKEN = "(?<![A-Za-z0-9])(?:SUB|IMSI|IMEI|ACC|CELL|NE)_[A-Z2-7]{12}(?![A-Za-z0-9])"
            + "|(?<![A-Za-z0-9])NET_[A-Z2-7]{8}\\.[A-Z2-7]{4}(?![A-Za-z0-9])";
    /** 10桁以上の数字の並び(間に空白かハイフンが1つずつ入ってもよい)。前後の文字は問わない。 */
    private static final Pattern DIGITS = Pattern.compile("(" + TOKEN + ")|\\+?\\d(?:[ \\-]?\\d){9,}", U);
    private static final Set<String> FILE_EXTENSIONS = Set.of("csv", "dat", "txt", "gz", "zip", "json", "xml", "log",
            "eml", "pdf", "tmp", "bak", "tar");

    /**
     * 自由文から平文を消す。ログの本文、属性の値と名前に使う。
     * 秘密とメール、身分証の番号、緯度経度は [REMOVED]、ホスト名・IPv4・セル ID はトークン、
     * PAN 形式と12桁(Aadhaar)は [REMOVED]、10桁以上の数字の並びはトークンか [REMOVED]。
     * 結果にもう一度かけても変わらない(出力の確認にも同じ関数を使う)。
     */
    public String scrubText(String text) {
        if (text == null) {
            return null;
        }
        String out = replace(AUTH, text, m -> m.group(1) + REMOVED);
        out = replace(BARE_AUTH, out, m -> m.group(1) + " " + REMOVED);
        out = replace(SECRET, out, m -> m.group(1) + "=" + REMOVED);
        out = replace(SK_KEY, out, m -> REMOVED);
        out = replace(EMAIL, out, m -> REMOVED);
        out = replace(ID_DOC, out, m -> m.group(1) + REMOVED);
        out = replace(COORDS, out, m -> REMOVED);
        out = replace(COORD_KEY, out, m -> m.group(1) + REMOVED);
        out = replace(HOST_LIKE, out, m -> isHostName(m.group()) ? host(m.group()) : m.group());
        out = replace(IPV4, out, m -> ipv4(m.group()));
        out = replace(ref.cellShape(), out, m -> cell(m.group()));
        out = replace(PAN, out, m -> REMOVED);
        out = replace(DIGITS, out, m -> m.group(1) != null ? m.group() : scrubDigits(m.group()));
        return out;
    }

    /** 事業者のホスト名か。*.opnet.example か、参照表(network_elements.csv)にある名前。 */
    public boolean isHostName(String name) {
        String lower = name.toLowerCase(java.util.Locale.ROOT);
        return lower.endsWith(".opnet.example") || ref.isKnownHost(lower);
    }

    /** この値を自由文の規則にかけても変わらないか(平文らしいものが残っていないか)。 */
    public boolean isClean(String text) {
        return text == null || scrubText(text).equals(text);
    }

    /**
     * ID やファイル名として、マスクせずに通してよい値か。
     * 形が合い、かつ識別子(電話番号・IMSI・IMEI のような数字だけの値、IP、ホスト名、セル ID、メール)に見えないこと。
     */
    public boolean isOpaqueId(String v) {
        return v != null && OPAQUE.matcher(v).matches() && !looksLikeIdentifier(v);
    }

    /** 識別子に見えるか: 数字だけの7桁以上、IP、ホスト名、セル ID、メール。 */
    public boolean looksLikeIdentifier(String v) {
        if (v == null) {
            return false;
        }
        if (NUMERIC_ONLY.matcher(v).matches() && digitsOf(v).length() >= 7) {
            return true;
        }
        if (IPV4.matcher(v).find() || ref.cellShape().matcher(v).find() || EMAIL.matcher(v).find()) {
            return true;
        }
        return hostLike(v);
    }

    /**
     * ID かファイル名のはずの値。通してよければそのまま、そうでなければ自由文の規則でトークンにし、
     * それでも識別子に見えるもの(知らないホスト名、7〜9桁の数字など)は [REMOVED] にする。
     */
    public String scrubOpaque(String v) {
        if (isOpaqueId(v)) {
            return v;
        }
        String t = scrubText(v);
        return looksLikeIdentifier(t) ? REMOVED : t;
    }

    private static final Pattern OPAQUE = Pattern.compile("[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}");
    private static final Pattern NUMERIC_ONLY = Pattern.compile("\\+?[0-9 .:\\-]+");
    private static final Pattern DOTTED = Pattern.compile("[A-Za-z0-9-]+(?:\\.[A-Za-z0-9-]+)+");

    /** ホスト名に見えるか。点で区切った名前で、最後がファイルの拡張子でないもの。 */
    private boolean hostLike(String v) {
        if (isHostName(v)) {
            return true;
        }
        if (!DOTTED.matcher(v).matches()) {
            return false;
        }
        String last = v.substring(v.lastIndexOf('.') + 1).toLowerCase(java.util.Locale.ROOT);
        boolean alphabetic = last.chars().allMatch(Character::isLetter);
        return alphabetic && !FILE_EXTENSIONS.contains(last);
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
