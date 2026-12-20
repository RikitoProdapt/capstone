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
        assertEquals("2026-12-11T10:05:00Z", header.get("created_at").asText());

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
        assertEquals("2026-12-11T10:05:00Z", trailer.get("created_at").asText(), "末尾行にも先頭行の作成時刻を付ける");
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
                + "\",\"line_no\":2,\"reason\":\"BAD_FIELD_COUNT\",\"arrived_at\":\"" + Json.iso(NOW)
                + "\",\"ne_token\":\"NE_ORGYTPFI2TTR\"}",     // 行の中身は載せない。ファイルを出した装置(トークン)だけ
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

    /** コードの欄(相手先など)は、読むときの形(英数字と _ . -)に合っても、識別子に見えれば出さない。 */
    @Test
    void identifierInACodeFieldIsHeldBack() {
        for (String partner : new String[] {"10.20.30.40", "gw-07.opnet.example", "123456789", "MH-MUM-04512"}) {
            String line = String.join(",", "R-0002", "9820012345", "404200123456789", "352099001761481", "roaming",
                    "2026-12-11T10:00:00Z", "60", "MH-MUM-04512", "T100", "1.00", "roam-voice", partner, "");
            List<OutRecord> r = csv(6, line);
            assertEquals(Topics.RA_REJECT, r.get(0).topic, partner);
            assertEquals("LEAK_GUARD", Json.parseOrNull(r.get(0).value).get("reason").asText(), partner);
            assertFalse(r.get(0).value.contains(partner), partner);
        }
        String ok = String.join(",", "R-0003", "9820012345", "404200123456789", "352099001761481", "roaming",
                "2026-12-11T10:00:00Z", "60", "MH-MUM-04512", "T100", "1.00", "roam-voice", "AREX1", "");
        assertEquals(Topics.RA_USAGE, csv(7, ok).get(0).topic);
    }

    @Test
    void rejectedLineWithShiftedColumnsDoesNotCarryClearNumbers() {
        csv(1, TestData.csvHeader(TestData.CSV_FILE, 123));
        // 時刻の形が違って退ける行。相手先の欄に番号、課金額の欄に10桁が入っている(欄がずれた行)
        String bad = "R-9,+919820012345,404200123456789,352099001761481,roaming,2026/12/11 10:00:00,61,"
                + "MH-MUM-04512,T100,9820012345,roam-data,98200-12345,";
        List<OutRecord> out = csv(2, bad);
        assertEquals(Topics.RA_REJECT, out.get(0).topic);
        JsonNode n = Json.parseOrNull(out.get(0).value);
        assertFalse(out.get(0).value.contains("9820012345") || out.get(0).value.contains("98200-12345"), out.get(0).value);
        assertTrue(n.get("partner_id").isNull());
        assertTrue(n.get("rated_amount").isNull());
        assertEquals("2026-12-11", n.get("usage_date").asText());     // 突き合わせに要る欄は残す
        assertTrue(n.get("sub_token").asText().startsWith("98XX-CIRCLE07-SUB_"));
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
                + "\"source_file\":\"STL_P01_20261211.csv\",\"line_no\":2,\"arrived_at\":\"" + Json.iso(NOW) + "\"}", r.get(0).value);
        JsonNode t = Json.parseOrNull(
                p.process(Topics.OP_SETTLEMENT, "P01", 3L, "#TRL,STL_P01_20261211.csv,1", store, NOW).get(0).value);
        assertEquals(1, t.get("arrived_count").asLong());
        assertTrue(t.get("created_at").isNull(), "精算のファイルに作成時刻は無い");
    }

    @Test
    void arrivalTimeIsWhenTheRecordLandedNotWhenWeProcessedIt() {
        String json = "{\"recharge_id\":\"RC-1\",\"msisdn\":\"919820012345\",\"channel\":\"wallet\",\"amount\":100,"
                + "\"balance_before\":12.5,\"balance_after\":112.50,\"timestamp\":\"2026-12-11T09:00:00Z\"}";
        long landed = NOW - 3 * 86_400_000L;        // 3日前に着地し、こちらの停止のあとで処理した
        JsonNode late = Json.parseOrNull(p.process(Topics.OP_RECHARGE, "919820012345", null, json, FileCtxStore.NONE, NOW,
                landed).get(0).value);
        assertEquals(Json.iso(landed), late.get("arrived_at").asText());

        long ahead = NOW + 86_400_000L;             // 着地の時刻がこちらの時計より先: 信じない
        JsonNode bad = Json.parseOrNull(p.process(Topics.OP_RECHARGE, "919820012345", null, json, FileCtxStore.NONE, NOW,
                ahead).get(0).value);
        assertEquals(Json.iso(NOW), bad.get("arrived_at").asText());

        JsonNode none = Json.parseOrNull(p.process(Topics.OP_RECHARGE, "919820012345", null, json, FileCtxStore.NONE, NOW,
                -1).get(0).value);
        assertEquals(Json.iso(NOW), none.get("arrived_at").asText());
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
    void typedLogAttributesAreMaskedByKeyAndTheirValuesRemovedFromTheMessage() {
        String base = "2026-12-11T10:00:01Z host=ocs-chg-01.del.opnet.example ip=10.20.1.10 level=WARN comp=charging ";
        // セル ID は自由文の規則に掛からない。キーの名前でトークンにし、本文の同じ値も置き換える。
        JsonNode cell = Json.parseOrNull(p.process(Topics.OP_LOG, "h", null, base
                + "event=CELL_LOOKUP_MISS cell=MH-MUM-04512 msg=\"cell MH-MUM-04512 not found in site table\"",
                FileCtxStore.NONE, NOW).get(0).value);
        assertEquals("CELL_7JQENLK6T53B", cell.get("attrs").get("cell").asText());
        assertEquals("C-118", cell.get("attrs").get("cell_cluster").asText());
        assertEquals("cell CELL_7JQENLK6T53B not found in site table", cell.get("message").asText());

        List<OutRecord> r = p.process(Topics.OP_LOG, "h", null, base
                + "event=BALANCE_QUERY_TIMEOUT msisdn=9820012345 imsi=404200123456789 imei=352099001761481 "
                + "account_no=PPA7433355577 billing_account=PPA0000000001 elapsed_ms=952 "
                + "msg=\"balance query for subscriber 9820012345 (PPA7433355577, imei 352099001761481) timed out\"",
                FileCtxStore.NONE, NOW);
        assertEquals(Topics.RA_LOG, r.get(0).topic);
        JsonNode n = Json.parseOrNull(r.get(0).value);
        JsonNode a = n.get("attrs");
        assertEquals("98XX-CIRCLE07-SUB_I4LO4P5GFFQE", a.get("msisdn").asText());
        assertEquals("IMSI_RPLK5R3BBULH", a.get("imsi").asText());
        assertEquals(TestData.masker().imei("352099001761481"), a.get("imei").asText());
        assertEquals(TestData.masker().account("PPA7433355577"), a.get("account_no").asText());
        assertEquals(TestData.masker().account("PPA0000000001"), a.get("billing_account").asText());
        assertEquals("952", a.get("elapsed_ms").asText());
        assertEquals("balance query for subscriber 98XX-CIRCLE07-SUB_I4LO4P5GFFQE (" + TestData.masker().account("PPA7433355577")
                + ", imei " + TestData.masker().imei("352099001761481") + ") timed out", n.get("message").asText());
        for (String clear : new String[] {"9820012345", "404200123456789", "352099001761481", "PPA7433355577", "PPA0000000001"}) {
            assertFalse(r.get(0).value.contains(clear), clear);
        }
        // 正規化できない msisdn は消す
        JsonNode bad = Json.parseOrNull(p.process(Topics.OP_LOG, "h", null, base + "event=X msisdn=12345 msg=\"x\"",
                FileCtxStore.NONE, NOW).get(0).value);
        assertEquals(Masker.REMOVED, bad.get("attrs").get("msisdn").asText());
    }

    static final String LOG_BASE =
            "2026-12-11T10:00:01Z host=ocs-chg-01.del.opnet.example ip=10.20.1.10 level=WARN comp=charging ";

    OutRecord logOut(String rest) {
        List<OutRecord> r = p.process(Topics.OP_LOG, "h", null, LOG_BASE + rest, FileCtxStore.NONE, NOW);
        assertEquals(1, r.size());
        return r.get(0);
    }

    @Test
    void identifiersInFileAndRecordAttributesAreNotPassedThrough() {
        // file と record は「そのまま通す」欄だが、識別子に見える値は通さない
        OutRecord r = logOut("event=RATING_ERROR record=9820054321 file=chg-08.del.opnet.example msg=\"\"");
        assertEquals(Topics.RA_LOG, r.topic);
        assertFalse(r.value.contains("9820054321"));
        assertFalse(r.value.contains("chg-08"));
        JsonNode a = Json.parseOrNull(r.value).get("attrs");
        assertEquals(TestData.masker().msisdn("9820054321"), a.get("record").asText());
        assertEquals(TestData.masker().host("chg-08.del.opnet.example"), a.get("file").asText());
        // 知らないホスト名、IP、セル ID、短めの数字だけの値も通さない
        for (String v : new String[] {"db1.internal.corp", "10.9.8.7", "MH-MUM-04512", "98200123", "404200123456789"}) {
            OutRecord x = logOut("event=RATING_ERROR record=" + v + " file=" + v + " msg=\"x\"");
            assertFalse(x.value.contains(v), v);
        }
        // 本物の形はそのまま
        JsonNode ok = Json.parseOrNull(logOut("event=RATING_ERROR record=R1261211000003536 file=" + TestData.CSV_FILE
                + " msg=\"x\"").value).get("attrs");
        assertEquals("R1261211000003536", ok.get("record").asText());
        assertEquals(TestData.CSV_FILE, ok.get("file").asText());
    }

    @Test
    void anotherSubscribersNumberInTheRecordIdColumnIsRejected() {
        csv(1, TestData.csvHeader(TestData.CSV_FILE, 123));
        // 欄がずれて、別の加入者の番号が record_id の欄に入った行
        for (String id : new String[] {"9820054321", "+919820054321", "404200123456789", "10.12.3.4",
                "chg-08.del.opnet.example", "MH-MUM-04512"}) {
            List<OutRecord> r = csv(2, TestData.csv(id, "9820012345", "1.00", "INC-1"));
            assertEquals(1, r.size(), id);
            assertEquals(Topics.RA_REJECT, r.get(0).topic, id);
            assertFalse(r.get(0).value.contains(id), id);
        }
        assertEquals("BAD_RECORD_ID", Json.parseOrNull(
                csv(3, TestData.csv("9820054321", "9820012345", "1.00", "")).get(0).value).get("reason").asText());
        // 数値の欄に入った電話番号も出さない
        List<OutRecord> q = csv(4, TestData.csv("R-1", "9820012345", "1.00", "").replace(",2048,", ",9820054321,"));
        assertEquals(Topics.RA_REJECT, q.get(0).topic);
        // チャージの ID も同じ
        List<OutRecord> rc = p.process(Topics.OP_RECHARGE, "k", null, "{\"recharge_id\":\"9820054321\",\"msisdn\":"
                + "\"9820012345\",\"channel\":\"retail\",\"amount\":10,\"balance_before\":1,\"balance_after\":11,"
                + "\"timestamp\":\"2026-12-11T09:00:00Z\"}", FileCtxStore.NONE, NOW);
        assertEquals(Topics.RA_REJECT, rc.get(0).topic);
    }

    @Test
    void secretsWithPrefixedNamesAndAuthorizationHeadersAreRemoved() {
        OutRecord r = logOut("event=HTTP_TRACE msg=\"call failed client_secret=abc123XYZ access_token: xyz789tok "
                + "db_password=hunter2pw X-Api-Key: k3y-v4lue Authorization: Basic dXNlcjpwYXNzd29yZA== "
                + "retry with Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig and refresh_token=\\\"rt-555\\\"\"");
        assertEquals(Topics.RA_LOG, r.topic);
        for (String clear : new String[] {"abc123XYZ", "xyz789tok", "hunter2pw", "k3y-v4lue", "dXNlcjpwYXNzd29yZA",
                "eyJhbGciOiJIUzI1NiJ9", "rt-555"}) {
            assertFalse(r.value.contains(clear), clear);
        }
        // 属性のキーに付いた名前でも消す
        OutRecord a = logOut("event=VAULT client_secret=abc123XYZ oauth_token=tok-1 msg=\"x\"");
        assertFalse(a.value.contains("abc123XYZ"));
        assertFalse(a.value.contains("tok-1"));
    }

    @Test
    void cellIdsAndGluedDigitRunsAreTokenisedAnywhere() {
        OutRecord r = logOut("event=HANDOVER target_cell=MH-MUM-04512 src_imsi=404200123456789 "
                + "msg=\"handover to MH-MUM-04512 failed, roaming cell XUS-NYC-33781, ref msisdn_9820012345x and id7011122233\"");
        assertEquals(Topics.RA_LOG, r.topic);
        JsonNode n = Json.parseOrNull(r.value);
        assertEquals("CELL_7JQENLK6T53B", n.get("attrs").get("target_cell").asText());
        assertEquals("IMSI_RPLK5R3BBULH", n.get("attrs").get("src_imsi").asText());
        for (String clear : new String[] {"MH-MUM-04512", "XUS-NYC-33781", "9820012345", "7011122233", "404200123456789"}) {
            assertFalse(r.value.contains(clear), clear);
        }
        assertTrue(n.get("message").asText().startsWith("handover to CELL_7JQENLK6T53B failed"));
        // 属性の名前に平文が入っていても出さない
        OutRecord k = logOut("event=X msisdn_9820012345=1 sub.7011122233=ok msg=\"x\"");
        assertFalse(k.value.contains("9820012345"));
        assertFalse(k.value.contains("7011122233"));
    }

    @Test
    void recordsDatedAheadOfArrivalAreRejected() {
        csv(1, TestData.csvHeader(TestData.CSV_FILE, 123)); // created 10:05
        // ファイルの作成時刻より後に始まった利用は、そのファイルに入るはずがない
        List<OutRecord> late = csv(2, TestData.csv("R-1", "9820012345", "1.00", "").replace("T10:00:00Z", "T10:05:01Z"));
        assertEquals("EVENT_TIME_IN_FUTURE", Json.parseOrNull(late.get(0).value).get("reason").asText());
        List<OutRecord> far = csv(3, TestData.csv("R-2", "9820012345", "1.00", "").replace("2026-12-11T10:00:00Z",
                "2099-01-01T00:00:00Z"));
        assertEquals("EVENT_TIME_IN_FUTURE", Json.parseOrNull(far.get(0).value).get("reason").asText());
        assertEquals(Topics.RA_USAGE, csv(4, TestData.csv("R-3", "9820012345", "1.00", "")).get(0).topic);
        // 末尾行の件数には、退けた行も入る(届いた行として数える)
        assertTrue(csv(5, "#TRL," + TestData.CSV_FILE + ",3").get(0).value.contains("\"arrived_count\":3"));
        // チャージとログは、届いた時刻 + 時計のずれの幅(既定 5分)まで
        String rc = "{\"recharge_id\":\"RC-1\",\"msisdn\":\"9820012345\",\"channel\":\"retail\",\"amount\":10,"
                + "\"balance_before\":1,\"balance_after\":11,\"timestamp\":\"%s\"}";
        assertEquals(Topics.RA_RECHARGE, p.process(Topics.OP_RECHARGE, "k", null,
                String.format(rc, Json.iso(NOW + 60_000)), FileCtxStore.NONE, NOW).get(0).topic);
        assertEquals("EVENT_TIME_IN_FUTURE", Json.parseOrNull(p.process(Topics.OP_RECHARGE, "k", null,
                String.format(rc, Json.iso(NOW + 600_000)), FileCtxStore.NONE, NOW).get(0).value).get("reason").asText());
        assertEquals(Topics.RA_REJECT, p.process(Topics.OP_LOG, "h", null, LOG_BASE.replace("2026-12-11", "2099-12-11")
                + "event=X msg=\"x\"", FileCtxStore.NONE, NOW).get(0).topic);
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
