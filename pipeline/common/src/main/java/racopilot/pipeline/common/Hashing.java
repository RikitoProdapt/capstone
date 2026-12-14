package racopilot.pipeline.common;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/** ID を作るためのハッシュ(鍵なし)。マスクには使わない。 */
public final class Hashing {
    private Hashing() {}

    private static final char[] HEX = "0123456789abcdef".toCharArray();

    public static byte[] sha256(String... parts) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            for (String p : parts) {
                md.update((p == null ? "" : p).getBytes(StandardCharsets.UTF_8));
                md.update((byte) 0x1F);
            }
            return md.digest();
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 が使えない");
        }
    }

    /** 先頭16バイトを16進にした32文字。 */
    public static String id(String... parts) {
        byte[] d = sha256(parts);
        char[] out = new char[32];
        for (int i = 0; i < 16; i++) {
            out[2 * i] = HEX[(d[i] >> 4) & 0xF];
            out[2 * i + 1] = HEX[d[i] & 0xF];
        }
        return new String(out);
    }
}
