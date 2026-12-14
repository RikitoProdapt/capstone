package racopilot.pipeline.masking;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.Map;
import org.junit.jupiter.api.Test;

/** 自由文の消し込みと、秘密の除去。 */
class ScrubTextTest {
    final Masker m = new Masker(MaskerTest.KEY, new RefTables(Map.of("9820", "CIRCLE07"), Map.of()));

    @Test
    void secretsAreRemoved() {
        assertEquals("api_key=[REMOVED] ok", m.scrubText("api_key=sk-live-123 ok"));
        assertEquals("password=[REMOVED]", m.scrubText("password: hunter2"));
        assertEquals("secret=[REMOVED] token=[REMOVED]", m.scrubText("secret=\"a b c\" token=xyz"));
        assertEquals("Authorization: Bearer [REMOVED] done", m.scrubText("Authorization: Bearer eyJhbGciOi.abc.def done"));
        assertEquals("API-KEY=[REMOVED]", m.scrubText("API-KEY=ABCDEF"));
    }

    @Test
    void identifiersBecomeTokens() {
        String out = m.scrubText("call from +91 98200 12345 via med-gw-01.blr.opnet.example (10.12.3.4)");
        assertEquals("call from 98XX-CIRCLE07-SUB_I4LO4P5GFFQE via NE_ORGYTPFI2TTR (NET_2BDR2ZW4.XAY2)", out);
        assertEquals("imsi IMSI_RPLK5R3BBULH seen", m.scrubText("imsi 404200123456789 seen"));
    }

    @Test
    void emailAadhaarPanAndLongDigitsAreRemoved() {
        assertEquals("mail [REMOVED] now", m.scrubText("mail ravi.k+x@example.co.in now"));
        assertEquals("aadhaar [REMOVED].", m.scrubText("aadhaar 2345 6789 0123."));
        assertEquals("pan [REMOVED]", m.scrubText("pan ABCDE1234F"));
        assertEquals("card [REMOVED]", m.scrubText("card 4111111111111111"));
        assertEquals("acct [REMOVED] x", m.scrubText("acct 12345678901 x"));
    }

    @Test
    void harmlessTextIsKept() {
        String s = "file USG_med-gw-01_20261211_000123.csv closed at 2026-12-11T10:00:00Z, 1200 records, code 404";
        assertEquals(s, m.scrubText(s));
    }

    @Test
    void noClearValueSurvives() {
        String in = "sub 9820012345 / 09820012345 / 919820012345 host CHG-02.del.OPNET.example ip 192.168.10.77 "
                + "token=abc123 mail a@b.io";
        String out = m.scrubText(in);
        for (String clear : new String[] {"9820012345", "CHG-02", "192.168.10.77", "abc123", "a@b.io"}) {
            assertFalse(out.contains(clear), clear);
        }
        assertTrue(out.contains("98XX-CIRCLE07-SUB_I4LO4P5GFFQE"));
    }
}
