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
    void prefixedSecretNamesAuthorizationSchemesCellIdsAndGluedDigits() {
        assertEquals("client_secret=[REMOVED] access_token=[REMOVED] db_password=[REMOVED]",
                m.scrubText("client_secret=abc123 access_token: xyz db_password=\"p w\""));
        assertEquals("Authorization: Basic [REMOVED]", m.scrubText("Authorization: Basic dXNlcjpwYXNz"));
        assertEquals("Authorization: Bearer [REMOVED]", m.scrubText("Authorization: Bearer abc.def.ghi"));
        assertEquals("Authorization: [REMOVED]", m.scrubText("Authorization: 0123456789abcdef"));
        assertEquals("handover to CELL_7JQENLK6T53B failed", m.scrubText("handover to MH-MUM-04512 failed"));
        assertEquals("msisdn_98XX-CIRCLE07-SUB_I4LO4P5GFFQEx", m.scrubText("msisdn_9820012345x"));
        // かけ直しても変わらない(出力の確認に同じ関数を使うため)
        for (String in : new String[] {"client_secret=abc123 password: x", "Authorization: Bearer abc.def.ghi and Basic "
                + "dXNlcjpwYXNzd29yZA==", "call +91 98200 12345 via med-gw-01.blr.opnet.example (10.12.3.4) MH-MUM-04512",
                "imsi 404200123456789 card 4111111111111111 mail a@b.io pan ABCDE1234F"}) {
            String once = m.scrubText(in);
            assertEquals(once, m.scrubText(once), in);
            assertTrue(m.isClean(once));
            assertFalse(m.isClean(in));
        }
    }

    @Test
    void coordinatesIdDocumentsAndBareKeysAreRemoved() {
        assertEquals("near [REMOVED] ok", m.scrubText("near 19.07601, 72.87765 ok"));
        assertEquals("lat=[REMOVED] lon=[REMOVED]", m.scrubText("lat=19.07601 lon=72.87765"));
        assertEquals("my voter ID is [REMOVED].", m.scrubText("my voter ID is ABC1234567."));
        assertEquals("passport [REMOVED], licence no: [REMOVED]", m.scrubText("passport K1234567, licence no: MH0220110012345"));
        // DL はデリーの circle の略号。セル ID は身分証として消さず、トークンにする
        assertEquals("tower " + m.cell("DL-DEL-21588") + " down", m.scrubText("tower DL-DEL-21588 down"));
        assertEquals("key [REMOVED] x", m.scrubText("key sk-proj-abcdefghijklmnop1234 x"));
        assertEquals("the epic plan PP199 v3.2 on 2026-12-11", m.scrubText("the epic plan PP199 v3.2 on 2026-12-11"));
    }

    @Test
    void opaqueIdsMustNotLookLikeIdentifiers() {
        for (String ok : new String[] {"R1261211000003536", "G1261130000000001", "RCH2611300000001", "R-0001",
                "USG_med-gw-01_20261211_000123.csv", "STL_AREX1_20261211.csv", "f1.csv"}) {
            assertTrue(m.isOpaqueId(ok), ok);
        }
        for (String bad : new String[] {"9820054321", "+919820054321", "98200-54321", "404200123456789", "1234567",
                "10.12.3.4", "chg-08.del.opnet.example", "db1.internal.corp", "MH-MUM-04512", "a@b.io", "has space", ""}) {
            assertFalse(m.isOpaqueId(bad), bad);
        }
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
