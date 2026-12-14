package racopilot.pipeline.intake;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.List;
import org.junit.jupiter.api.Test;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;
import racopilot.pipeline.masking.Masker;

/** 1行ずつの変換。Flink なしで確かめる。 */
class IntakeProcessorTest {
    static final long NOW = 1797000000000L;
    final IntakeProcessor p = new IntakeProcessor(TestData.masker());
    final TestData.MemStore store = new TestData.MemStore();

    List<OutRecord> csv(long lineNo, String line) {
        return p.process(Topics.OP_USAGE_CSV, TestData.CSV_FILE, lineNo, line, store, NOW);
    }

    @Test
    void csvFileBecomesMaskedRecordsWithFileContext() {
        List<OutRecord> h = csv(1, TestData.csvHeader(TestData.CSV_FILE, 123));
        assertEquals(1, h.size());
        JsonNode header = Json.parseOrNull(h.get(0).value);
        assertEquals(Topics.RA_FILE, h.get(0).topic);
        assertEquals(TestData.CSV_FILE, h.get(0).key);
        assertEquals("HEADER", header.get("kind").asText());
        assertEquals("usage.csv", header.get("stream").asText());
        assertEquals("NE_ORGYTPFI2TTR", header.get("ne_token").asText());
        assertEquals(123, header.get("file_seq").asLong());
        assertTrue(header.get("declared_count").isNull());

        List<OutRecord> r = csv(2, TestData.csv("R-0001", "+91 98200 12345", "12.5", "INC-7"));
        assertEquals(2, r.size());
        JsonNode u = Json.parseOrNull(r.get(0).value);
        assertEquals(Topics.RA_USAGE, r.get(0).topic);
        assertEquals("98XX-CIRCLE07-SUB_I4LO4P5GFFQE", r.get(0).key);
        assertEquals("98XX-CIRCLE07-SUB_I4LO4P5GFFQE", u.get("sub_token").asText());
        assertEquals("IMSI_RPLK5R3BBULH", u.get("imsi_token").asText());
        assertTrue(u.get("imei_token").asText().startsWith("IMEI_"));
        assertEquals("CIRCLE07", u.get("circle").asText());
        assertEquals("CELL_7JQENLK6T53B", u.get("cell_token").asText());
        assertEquals("C-118", u.get("cell_cluster").asText());
        assertEquals("KB", u.get("unit").asText());
        assertEquals("2026-12-11T10:00:00Z", u.get("start_time").asText());
        assertEquals("NE_ORGYTPFI2TTR", u.get("ne_token").asText());
        assertEquals(TestData.CSV_FILE, u.get("source_file").asText());
        assertEquals(123, u.get("file_seq").asLong());
        assertEquals(2, u.get("line_no").asLong());
        assertEquals("csv", u.get("format").asText());
        assertEquals(Json.iso(NOW), u.get("arrived_at").asText());
        assertTrue(r.get(0).value.contains("\"rated_amount\":12.50"), "金額は小数2桁");
        assertTrue(u.get("partner_id").isNull());
        // 評価用のラベルは別のトピックへ。利用記録には残さない。
        assertFalse(u.has("gt_incident_id"));
        assertFalse(r.get(0).value.contains("INC-7"));
        assertEquals(Topics.EVAL_LABEL, r.get(1).topic);
        assertEquals("R-0001", r.get(1).key);
        assertEquals("{\"record_id\":\"R-0001\",\"gt_incident_id\":\"INC-7\"}", r.get(1).value);

        List<OutRecord> r2 = csv(3, TestData.csv("R-0002", "9820012345", "", ""));
        assertEquals(1, r2.size());
        assertTrue(Json.parseOrNull(r2.get(0).value).get("rated_amount").isNull());

        List<OutRecord> t = csv(4, "#TRL," + TestData.CSV_FILE + ",3");
        JsonNode trailer = Json.parseOrNull(t.get(0).value);
        assertEquals("TRAILER", trailer.get("kind").asText());
        assertEquals(3, trailer.get("declared_count").asLong());
        assertEquals(2, trailer.get("arrived_count").asLong());
        assertNull(store.ctx, "末尾行で文脈を消す");
    }

    @Test
    void unparseableLineGoesToRejectWithoutItsContent() {
        csv(1, TestData.csvHeader(TestData.CSV_FILE, 123));
        String bad = "R-9,+919820012345,404200123456789,garbage";
        List<OutRecord> r = csv(2, bad);
        assertEquals(1, r.size());
        assertEquals(Topics.RA_REJECT, r.get(0).topic);
        assertEquals("usage.csv", r.get(0).key);
        assertEquals("{\"source\":\"usage.csv\",\"source_file\":\"" + TestData.CSV_FILE
                + "\",\"line_no\":2,\"reason\":\"BAD_FIELD_COUNT\",\"arrived_at\":\"" + Json.iso(NOW) + "\"}",
                r.get(0).value);
        // 退けた行も「届いた行」に数える
        JsonNode trailer = Json.parseOrNull(csv(3, "#TRL," + TestData.CSV_FILE + ",1").get(0).value);
        assertEquals(1, trailer.get("arrived_count").asLong());
    }

    @Test
    void recordWithoutHeaderIsKeptWithNullElement() {
        List<OutRecord> r = csv(5, TestData.csv("R-0001", "9820012345", "1.00", ""));
        JsonNode u = Json.parseOrNull(r.get(0).value);
        assertTrue(u.get("ne_token").isNull());
        assertTrue(u.get("file_seq").isNull());
        assertEquals(TestData.CSV_FILE, u.get("source_file").asText());
    }

    @Test
    void fixedWidthFile() {
        String host = "med-gw-02.blr.opnet.example";
        List<OutRecord> h = p.process(Topics.OP_USAGE_FW, TestData.FW_FILE, 1L,
                TestData.fwHeader(TestData.FW_FILE, host, 7), store, NOW);
        assertEquals("usage.fw", Json.parseOrNull(h.get(0).value).get("stream").asText());
        List<OutRecord> r = p.process(Topics.OP_USAGE_FW, TestData.FW_FILE, 2L,
                TestData.fw("R-FW-1", "+919820012345", "roaming", "61", "12.50", "roam-voice", "P01", "INC-2"), store, NOW);
        JsonNode u = Json.parseOrNull(r.get(0).value);
        assertEquals("fw", u.get("format").asText());
        assertEquals("sec", u.get("unit").asText());
        assertEquals("P01", u.get("partner_id").asText());
        assertEquals(TestData.masker().host(host), u.get("ne_token").asText());
        assertEquals(Topics.EVAL_LABEL, r.get(1).topic);
        List<OutRecord> bad = p.process(Topics.OP_USAGE_FW, TestData.FW_FILE, 3L, "D   too short 9820012345", store, NOW);
        assertEquals(Topics.RA_REJECT, bad.get(0).topic);
        assertFalse(bad.get(0).value.contains("9820012345"));
        assertEquals("BAD_LENGTH", Json.parseOrNull(bad.get(0).value).get("reason").asText());
    }

    @Test
    void settlementFile() {
        List<OutRecord> h = p.process(Topics.OP_SETTLEMENT, "P01", 1L, "#HDR,STL_P01_20261211.csv,P01,2026-12-11", store, NOW);
        JsonNode header = Json.parseOrNull(h.get(0).value);
        assertEquals("settlement", header.get("stream").asText());
        assertEquals("P01", header.get("partner_id").asText());
        assertTrue(header.get("ne_token").isNull());
        List<OutRecord> r = p.process(Topics.OP_SETTLEMENT, "P01", 2L, "P01,2026-12-11,roaming,roam-voice,120,345.6", store, NOW);
        assertEquals(Topics.RA_SETTLEMENT, r.get(0).topic);
        assertEquals("P01", r.get(0).key);
        assertEquals("{\"partner_id\":\"P01\",\"usage_date\":\"2026-12-11\",\"service\":\"roaming\","
                + "\"rating_group\":\"roam-voice\",\"record_count\":120,\"settled_amount\":345.60,"
                + "\"source_file\":\"STL_P01_20261211.csv\",\"arrived_at\":\"" + Json.iso(NOW) + "\"}", r.get(0).value);
        JsonNode t = Json.parseOrNull(
                p.process(Topics.OP_SETTLEMENT, "P01", 3L, "#TRL,STL_P01_20261211.csv,1", store, NOW).get(0).value);
        assertEquals(1, t.get("arrived_count").asLong());
    }

    @Test
    void recharge() {
        String json = "{\"recharge_id\":\"RC-1\",\"msisdn\":\"919820012345\",\"channel\":\"wallet\",\"amount\":100,"
                + "\"balance_before\":12.5,\"balance_after\":112.50,\"timestamp\":\"2026-12-11T09:00:00Z\"}";
        List<OutRecord> r = p.process(Topics.OP_RECHARGE, "919820012345", null, json, FileCtxStore.NONE, NOW);
        assertEquals(Topics.RA_RECHARGE, r.get(0).topic);
        assertEquals("98XX-CIRCLE07-SUB_I4LO4P5GFFQE", r.get(0).key);
        assertEquals("{\"recharge_id\":\"RC-1\",\"sub_token\":\"98XX-CIRCLE07-SUB_I4LO4P5GFFQE\",\"circle\":\"CIRCLE07\","
                + "\"channel\":\"wallet\",\"amount\":100.00,\"balance_before\":12.50,\"balance_after\":112.50,"
                + "\"ts\":\"2026-12-11T09:00:00Z\",\"arrived_at\":\"" + Json.iso(NOW) + "\"}", r.get(0).value);

        for (String bad : new String[] {"{not json 9820012345", json.replace("wallet", "atm"),
                json.replace("919820012345", "123"), json.replace("12.5,", "\"x\",")}) {
            List<OutRecord> rej = p.process(Topics.OP_RECHARGE, "919820012345", null, bad, FileCtxStore.NONE, NOW);
            assertEquals(Topics.RA_REJECT, rej.get(0).topic);
            assertEquals("recharge", rej.get(0).key);
            assertFalse(rej.get(0).value.contains("9820012345"));
        }
    }

    @Test
    void logLineSecretsAndTokens() {
        String line = "2026-12-11T10:00:01Z host=MED-GW-01.blr.opnet.example ip=10.12.3.4 level=WARN comp=mediation "
                + "event=FILE_CLOSE file=" + TestData.CSV_FILE + " seq=123 records_in=100 records_out=97 "
                + "api_key=AKsecret123 password=\"p w d\" peer=chg-01.del.opnet.example msisdn=+919820012345 "
                + "record=R-0001 Authorization: Bearer eyJabc.def.ghi "
                + "msg=\"closed by med-gw-01.blr.opnet.example from 10.12.3.99, caller 98200 12345, "
                + "token=st-xyz mail ops@opnet.example pan ABCDE1234F aadhaar 2345 6789 0123\"";
        List<OutRecord> r = p.process(Topics.OP_LOG, "med-gw-01.blr.opnet.example", null, line, FileCtxStore.NONE, NOW);
        assertEquals(1, r.size());
        assertEquals(Topics.RA_LOG, r.get(0).topic);
        assertEquals("NE_ORGYTPFI2TTR", r.get(0).key);
        JsonNode n = Json.parseOrNull(r.get(0).value);
        assertEquals("2026-12-11T10:00:01Z", n.get("ts").asText());
        assertEquals("NE_ORGYTPFI2TTR", n.get("ne_token").asText());
        assertEquals("NET_2BDR2ZW4.XAY2", n.get("net_token").asText());
        assertEquals("WARN", n.get("level").asText());
        assertEquals("mediation", n.get("component").asText());
        assertEquals("FILE_CLOSE", n.get("event").asText());
        JsonNode a = n.get("attrs");
        assertEquals(TestData.CSV_FILE, a.get("file").asText());
        assertEquals("R-0001", a.get("record").asText());
        assertEquals("123", a.get("seq").asText());
        assertEquals("100", a.get("records_in").asText());
        assertEquals("97", a.get("records_out").asText());
        assertEquals(Masker.REMOVED, a.get("api_key").asText());
        assertEquals(Masker.REMOVED, a.get("password").asText());
        assertEquals(TestData.masker().host("chg-01.del.opnet.example"), a.get("peer").asText());
        assertEquals("98XX-CIRCLE07-SUB_I4LO4P5GFFQE", a.get("msisdn").asText());
        assertFalse(a.has("host"));
        assertFalse(a.has("ip"));
        assertEquals("Authorization: Bearer [REMOVED] closed by NE_ORGYTPFI2TTR from NET_2BDR2ZW4.4NMI, "
                + "caller 98XX-CIRCLE07-SUB_I4LO4P5GFFQE, token=[REMOVED] mail [REMOVED] pan [REMOVED] aadhaar [REMOVED]",
                n.get("message").asText());
        for (String clear : new String[] {"AKsecret123", "p w d", "eyJabc", "st-xyz", "9820012345", "98200 12345",
                "10.12.3", "opnet.example", "ABCDE1234F", "2345 6789"}) {
            assertFalse(r.get(0).value.toLowerCase().contains(clear.toLowerCase()), clear);
        }
    }

    @Test
    void malformedLogLinesAreRejected() {
        for (String bad : new String[] {"no timestamp host=a.b ip=1.2.3.4",
                "2026-12-11T10:00:01Z ip=10.12.3.4 level=INFO comp=mediation event=X msg=\"no host\"",
                "2026-12-11T10:00:01Z host=h.opnet.example ip=999.1.1.1 level=INFO comp=mediation event=X msg=\"x\"",
                "2026-12-11T10:00:01Z host=h.opnet.example ip=10.1.1.1 comp=mediation event=X msg=\"x\"", ""}) {
            List<OutRecord> r = p.process(Topics.OP_LOG, "h.opnet.example", null, bad, FileCtxStore.NONE, NOW);
            assertEquals(Topics.RA_REJECT, r.get(0).topic, bad);
            assertFalse(r.get(0).value.contains("opnet"));
        }
    }
}
