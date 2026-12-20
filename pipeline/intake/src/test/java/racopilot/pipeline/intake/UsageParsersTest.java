package racopilot.pipeline.intake;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.math.BigDecimal;
import org.junit.jupiter.api.Test;
import racopilot.pipeline.intake.Parsed.SettlementHeader;
import racopilot.pipeline.intake.Parsed.SettlementRow;
import racopilot.pipeline.intake.Parsed.Trailer;
import racopilot.pipeline.intake.Parsed.UsageHeader;
import racopilot.pipeline.intake.Parsed.UsageLine;

/** CSV と固定長の解析。壊れた行は理由のコードだけを返す。 */
class UsageParsersTest {

    @Test
    void csvHeaderRecordTrailer() throws Exception {
        UsageHeader h = assertInstanceOf(UsageHeader.class, UsageParsers.parseCsv(TestData.csvHeader(TestData.CSV_FILE, 123)));
        assertEquals(TestData.CSV_FILE, h.file());
        assertEquals(TestData.HOST, h.neHost());
        assertEquals(123, h.seq());

        UsageLine u = assertInstanceOf(UsageLine.class,
                UsageParsers.parseCsv("R-0001,+919820012345,404200123456789,352099001761481,roaming,"
                        + "2026-12-11T10:00:00Z,61,MH-MUM-04512,T100,12.50,roam-voice,P01,INC-1\r\n"));
        assertEquals("R-0001", u.recordId());
        assertEquals("roaming", u.service());
        assertEquals(new BigDecimal("61"), u.quantity());
        assertEquals(new BigDecimal("12.50"), u.ratedAmount());
        assertEquals("roam-voice", u.ratingGroup());
        assertEquals("P01", u.partnerId());
        assertEquals("INC-1", u.gtIncidentId());

        Trailer t = assertInstanceOf(Trailer.class, UsageParsers.parseCsv("#TRL," + TestData.CSV_FILE + ",42"));
        assertEquals(42, t.declaredCount());
    }

    @Test
    void csvEmptyRatedAmountMeansUnrated() throws Exception {
        UsageLine u = (UsageLine) UsageParsers.parseCsv(TestData.csv("R-2", "9820012345", "", ""));
        assertNull(u.ratedAmount());
        assertNull(u.partnerId());
        assertNull(u.gtIncidentId());
    }

    @Test
    void csvMalformedLines() {
        assertReject("BAD_FIELD_COUNT", () -> UsageParsers.parseCsv("R-1,9820012345,404200123456789"));
        assertReject("BAD_MSISDN", () -> UsageParsers.parseCsv(TestData.csv("R-1", "12345", "1.00", "")));
        assertReject("BAD_RECORD_ID", () -> UsageParsers.parseCsv(TestData.csv("", "9820012345", "1.00", "")));
        assertReject("BAD_RATED_AMOUNT", () -> UsageParsers.parseCsv(TestData.csv("R-1", "9820012345", "abc", "")));
        assertReject("BAD_SERVICE", () -> UsageParsers.parseCsv(
                TestData.csv("R-1", "9820012345", "1.00", "").replace(",data,", ",video,")));
        assertReject("BAD_START_TIME", () -> UsageParsers.parseCsv(
                TestData.csv("R-1", "9820012345", "1.00", "").replace("2026-12-11T10:00:00Z", "2026-12-11 10:00")));
        assertReject("BAD_QUANTITY", () -> UsageParsers.parseCsv(
                TestData.csv("R-1", "9820012345", "1.00", "").replace(",2048,", ",-5,")));
        // 欄がずれて電話番号が tariff_id に入った行は通さない
        assertReject("BAD_TARIFF_ID", () -> UsageParsers.parseCsv(
                TestData.csv("R-1", "9820012345", "1.00", "").replace(",T100,", ",9820012345,")));
        assertReject("BAD_HEADER", () -> UsageParsers.parseCsv("#HDR,only,three"));
        assertReject("BAD_TRAILER", () -> UsageParsers.parseCsv("#TRL," + TestData.CSV_FILE + ",x"));
        assertReject("EMPTY_LINE", () -> UsageParsers.parseCsv(""));
    }

    @Test
    void fixedWidthHeaderRecordTrailer() throws Exception {
        UsageHeader h = assertInstanceOf(UsageHeader.class,
                UsageParsers.parseFixedWidth(TestData.fwHeader(TestData.FW_FILE, "med-gw-02.blr.opnet.example", 7)));
        assertEquals(TestData.FW_FILE, h.file());
        assertEquals(7, h.seq());

        String line = TestData.fw("R-FW-1", "+919820012345", "voice", "125", "2.50", "local", "", "INC-2");
        assertEquals(163, line.length());
        UsageLine u = assertInstanceOf(UsageLine.class, UsageParsers.parseFixedWidth(line));
        assertEquals("R-FW-1", u.recordId());
        assertEquals("+919820012345", u.msisdn());
        assertEquals(new BigDecimal("125"), u.quantity());
        assertEquals(new BigDecimal("2.50"), u.ratedAmount());
        assertEquals("local", u.ratingGroup());
        assertNull(u.partnerId());
        assertEquals("INC-2", u.gtIncidentId());

        UsageLine unrated = (UsageLine) UsageParsers.parseFixedWidth(
                TestData.fw("R-FW-2", "9820012345", "roaming", "10", "", "roam-data", "P01", ""));
        assertNull(unrated.ratedAmount());
        assertEquals("P01", unrated.partnerId());

        Trailer t = assertInstanceOf(Trailer.class, UsageParsers.parseFixedWidth(TestData.fwTrailer(TestData.FW_FILE, 2)));
        assertEquals(2, t.declaredCount());
    }

    @Test
    void fixedWidthMalformedLines() {
        String ok = TestData.fw("R-FW-1", "9820012345", "voice", "125", "2.50", "local", "", "");
        assertReject("BAD_LENGTH", () -> UsageParsers.parseFixedWidth(ok.substring(0, 100)));
        assertReject("BAD_LENGTH", () -> UsageParsers.parseFixedWidth(ok + "X"));
        assertReject("BAD_LINE_TYPE", () -> UsageParsers.parseFixedWidth("X" + ok.substring(1)));
        // 1桁ずれると項目の境界が崩れる
        assertThrows(RejectException.class, () -> UsageParsers.parseFixedWidth("D " + ok.substring(1, ok.length() - 1)));
        assertReject("BAD_HEADER", () -> UsageParsers.parseFixedWidth("H" + TestData.left("f.dat", 40)));
        assertReject("BAD_TRAILER", () -> UsageParsers.parseFixedWidth("T" + TestData.left(TestData.FW_FILE, 40) + "      xy"));
    }

    @Test
    void settlementLines() throws Exception {
        SettlementHeader h = assertInstanceOf(SettlementHeader.class,
                SettlementParser.parse("#HDR,STL_P01_20261211.csv,P01,2026-12-11"));
        assertEquals("P01", h.partnerId());
        SettlementRow r = assertInstanceOf(SettlementRow.class,
                SettlementParser.parse("P01,20261211,roaming,roam-voice,120,345.60"));
        assertEquals("2026-12-11", r.usageDate());
        assertEquals(120, r.recordCount());
        assertEquals(new BigDecimal("345.60"), r.settledAmount());
        assertInstanceOf(Trailer.class, SettlementParser.parse("#TRL,STL_P01_20261211.csv,3"));
        assertReject("BAD_FIELD_COUNT", () -> SettlementParser.parse("P01,2026-12-11,roaming"));
        assertReject("BAD_USAGE_DATE", () -> SettlementParser.parse("P01,11/12/2026,roaming,roam-voice,1,1.00"));
        assertReject("BAD_SETTLED_AMOUNT", () -> SettlementParser.parse("P01,2026-12-11,roaming,roam-voice,1,x"));
    }

    @Test
    void rejectCarriesOnlyTheReasonCode() {
        String line = TestData.csv("R-1", "12345", "1.00", "");
        RejectException e = assertThrows(RejectException.class, () -> UsageParsers.parseCsv(line));
        assertEquals("BAD_MSISDN", e.getMessage());
        assertEquals(0, e.getStackTrace().length);
        assertFalse(e.toString().contains("404200123456789"));
    }

    interface Call {
        void run() throws Exception;
    }

    static void assertReject(String reason, Call c) {
        RejectException e = assertThrows(RejectException.class, c::run);
        assertEquals(reason, e.reason());
    }

    @Test
    void rejectedLineKeepsOnlyTheFieldsTheChecksNeed() {
        // 時刻の形が違って退ける行でも、相手先・利用日・サービス・rating_group・課金額は拾う(番号や端末の欄は拾わない)
        String bad = "R1261209000004146,+919820012345,404200123456789,352099001761481,roaming,2026/12/09 06:36:41,256,"
                + "XTH-BKK-99253,TRF-023,9.95,roam-voice,THAX5,";
        assertThrows(RejectException.class, () -> UsageParsers.parseCsv(bad));
        UsageParsers.RejectHint h = UsageParsers.rejectHint(bad, true);
        assertEquals(new UsageParsers.RejectHint("R1261209000004146", "+919820012345", "2026-12-09T06:36:41Z", "THAX5",
                "2026-12-09", "roaming", "roam-voice", new BigDecimal("9.95")), h);
        // 番号が空の行は、番号を拾わない(加入者が分からない)
        UsageParsers.RejectHint noNumber = UsageParsers.rejectHint(TestData.csv("R-1", "", "1.00", ""), true);
        assertNull(noNumber.msisdn());
        assertEquals(new BigDecimal("1.00"), noNumber.ratedAmount());
        // 欄の数が合わない行は、欄の位置が分からないので何も拾わない
        assertNull(UsageParsers.rejectHint("R-1,9820012345,404200123456789", true));
    }
}
