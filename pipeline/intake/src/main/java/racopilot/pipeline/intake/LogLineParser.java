package racopilot.pipeline.intake;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Pattern;
import racopilot.pipeline.intake.Parsed.LogLine;

/**
 * ログの1行の解析。
 * {@code <ts> host=<fqdn> ip=<ipv4> level=<L> comp=<C> event=<E> <k=v …> msg="<自由文>"}
 * ここでは分解だけを行う。マスクは IntakeProcessor が行う。
 */
public final class LogLineParser {
    private LogLineParser() {}

    private static final Pattern KEY = Pattern.compile("[A-Za-z_][A-Za-z0-9_.-]{0,39}");
    private static final Pattern LEVEL = Pattern.compile("[A-Za-z]{1,10}");
    private static final Pattern COMPONENT = Pattern.compile("[A-Za-z][A-Za-z0-9_-]{0,31}");
    private static final Pattern EVENT = Pattern.compile("[A-Za-z][A-Za-z0-9_]{0,47}");

    public static LogLine parse(String line) throws RejectException {
        if (line == null || line.isBlank()) {
            throw new RejectException("EMPTY_LINE");
        }
        String l = UsageParsers.stripEol(line).trim();
        int sp = l.indexOf(' ');
        if (sp < 0) {
            throw new RejectException("BAD_LOG_LINE");
        }
        Instant ts = Fields.time(l.substring(0, sp), "BAD_TIMESTAMP");

        Map<String, String> kv = new LinkedHashMap<>();
        StringBuilder residue = new StringBuilder();
        String message = null;
        int i = sp;
        int n = l.length();
        while (i < n) {
            while (i < n && l.charAt(i) == ' ') {
                i++;
            }
            if (i >= n) {
                break;
            }
            if (l.startsWith("msg=", i)) {
                // msg は行の最後まで。前後の引用符は外す。
                String rest = l.substring(i + 4);
                if (rest.length() >= 2 && rest.charAt(0) == '"' && rest.charAt(rest.length() - 1) == '"') {
                    rest = rest.substring(1, rest.length() - 1);
                } else if (!rest.isEmpty() && rest.charAt(0) == '"') {
                    rest = rest.substring(1);
                }
                message = rest;
                break;
            }
            int end = i;
            int eq = -1;
            while (end < n && l.charAt(end) != ' ') {
                if (l.charAt(end) == '=' && eq < 0) {
                    eq = end;
                    if (end + 1 < n && l.charAt(end + 1) == '"') {
                        // 引用符つきの値は、閉じる引用符まで
                        int close = l.indexOf('"', end + 2);
                        end = close < 0 ? n : close + 1;
                        break;
                    }
                }
                end++;
            }
            String token = l.substring(i, end);
            String key = eq < 0 ? null : l.substring(i, eq);
            if (key != null && KEY.matcher(key).matches()) {
                String value = l.substring(eq + 1, end);
                if (value.length() >= 2 && value.charAt(0) == '"' && value.charAt(value.length() - 1) == '"') {
                    value = value.substring(1, value.length() - 1);
                }
                kv.put(key, value);
            } else {
                residue.append(residue.length() == 0 ? "" : " ").append(token);
            }
            i = end;
        }

        String host = Fields.host(kv.remove("host"), "BAD_HOST");
        String ip = kv.containsKey("ip") ? Fields.ipv4(kv.remove("ip"), "BAD_IP") : null;
        String level = required(LEVEL, kv.remove("level"), "BAD_LEVEL");
        String comp = required(COMPONENT, kv.remove("comp"), "BAD_COMPONENT");
        String event = required(EVENT, kv.remove("event"), "BAD_EVENT");
        return new LogLine(ts, host, ip, level, comp, event, kv, message == null ? "" : message, residue.toString());
    }

    private static String required(Pattern p, String v, String reason) throws RejectException {
        if (v == null || !p.matcher(v).matches()) {
            throw new RejectException(reason);
        }
        return v;
    }
}
