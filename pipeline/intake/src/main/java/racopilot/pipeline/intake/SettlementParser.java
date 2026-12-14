package racopilot.pipeline.intake;

import racopilot.pipeline.intake.Parsed.SettlementHeader;
import racopilot.pipeline.intake.Parsed.SettlementRow;
import racopilot.pipeline.intake.Parsed.Trailer;

/** 精算ファイルの行の解析。 */
public final class SettlementParser {
    private SettlementParser() {}

    public static Parsed parse(String line) throws RejectException {
        if (line == null || line.isEmpty()) {
            throw new RejectException("EMPTY_LINE");
        }
        String[] p = UsageParsers.stripEol(line).split(",", -1);
        if (p[0].equals("#HDR")) {
            if (p.length != 4) {
                throw new RejectException("BAD_HEADER");
            }
            return new SettlementHeader(Fields.file(p[1], "BAD_HEADER"), Fields.code(p[2], "BAD_HEADER"),
                    Fields.date(p[3], "BAD_HEADER"));
        }
        if (p[0].equals("#TRL")) {
            if (p.length != 3) {
                throw new RejectException("BAD_TRAILER");
            }
            return new Trailer(Fields.file(p[1], "BAD_TRAILER"), Fields.count(p[2], "BAD_TRAILER"));
        }
        if (p.length != 6) {
            throw new RejectException("BAD_FIELD_COUNT");
        }
        return new SettlementRow(Fields.code(p[0], "BAD_PARTNER_ID"), Fields.date(p[1], "BAD_USAGE_DATE"),
                Fields.service(p[2]), Fields.ratingGroup(p[3]), Fields.count(p[4], "BAD_RECORD_COUNT"),
                Fields.money(p[5], "BAD_SETTLED_AMOUNT"));
    }
}
