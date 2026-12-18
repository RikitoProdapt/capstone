package racopilot.pipeline.checks;

import java.math.BigDecimal;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.apache.flink.api.common.functions.OpenContext;
import org.apache.flink.api.common.state.MapState;
import org.apache.flink.api.common.state.MapStateDescriptor;
import org.apache.flink.api.common.state.StateTtlConfig;
import org.apache.flink.api.common.state.ValueState;
import org.apache.flink.api.common.state.ValueStateDescriptor;
import org.apache.flink.api.common.typeinfo.TypeInformation;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.LogEvent;
import racopilot.pipeline.checks.Model.Reject;
import racopilot.pipeline.checks.Model.SettleEvent;
import racopilot.pipeline.checks.Model.SettlementLine;
import racopilot.pipeline.common.Clock;

/** ログ、退けた行、精算の検査。どれも記録が届いたときに判定する。 */
public final class SmallChecks {
    private SmallChecks() {}

    /**
     * MEDIATION_IN_OUT_DIFF。キーは ne_token。FILE_CLOSE のログで records_in ≠ records_out なら出す。
     * 同じファイルの FILE_CLOSE がもう一度届いたら捨てる。
     */
    public static class LogChecks extends KeyedProcessFunction<String, LogEvent, FindingUpdate> {
        private static final long serialVersionUID = 1L;
        private final long retentionMs;
        private final Clock clock;
        private transient MapState<String, Long> seen;
        private transient ValueState<Long> lastPrune;

        public LogChecks(ChecksSettings settings, Clock clock) {
            this.retentionMs = settings.retentionMs();
            this.clock = clock;
        }

        @Override
        public void open(OpenContext openContext) {
            seen = getRuntimeContext().getMapState(new MapStateDescriptor<>("seen-closes", Types.STRING, Types.LONG));
            lastPrune = getRuntimeContext().getState(new ValueStateDescriptor<>("last-prune", Types.LONG));
        }

        @Override
        public void processElement(LogEvent l, Context ctx, Collector<FindingUpdate> out) throws Exception {
            String ref = l.file != null ? l.file : l.neToken + "@" + l.tsMs;
            if (seen.contains(ref)) {
                return;
            }
            seen.put(ref, l.tsMs);
            if (l.recordsIn != null && l.recordsOut != null && !l.recordsIn.equals(l.recordsOut)) {
                Finding f = Findings.create(Findings.MEDIATION_IN_OUT_DIFF, "log", ref, l.tsMs, clock.nowMs());
                f.neToken = l.neToken;
                f.sourceFile = l.file;
                f.expected = BigDecimal.valueOf(l.recordsIn);
                f.actual = BigDecimal.valueOf(l.recordsOut);
                f.detail.put("records_in", Long.toString(l.recordsIn));
                f.detail.put("records_out", Long.toString(l.recordsOut));
                f.detail.put("lost", Long.toString(l.recordsIn - l.recordsOut));
                out.collect(Findings.opened(f));
            }
            // 古い確認の記録を消す。基準はこの装置のログの時刻。
            Long last = lastPrune.value();
            if (last == null) {
                lastPrune.update(l.tsMs);
            } else if (l.tsMs - last >= retentionMs / 8) {
                List<String> old = new ArrayList<>();
                for (Map.Entry<String, Long> e : seen.entries()) {
                    if (e.getValue() < l.tsMs - retentionMs) {
                        old.add(e.getKey());
                    }
                }
                for (String k : old) {
                    seen.remove(k);
                }
                lastPrune.update(l.tsMs);
            }
        }
    }

    /**
     * PARSE_REJECT。キーはファイル(無ければ入力の種類)。同じファイルの同じ行は1回だけ出す。
     * ファイルは読み終えたら次の記録が来ないので、この確認の記録だけは実時間の TTL で消す。
     */
    public static class RejectChecks extends KeyedProcessFunction<String, Reject, FindingUpdate> {
        private static final long serialVersionUID = 1L;
        private final long ttlDays;
        private final Clock clock;
        private transient MapState<Long, Boolean> seenLines;

        public RejectChecks(ChecksSettings settings, Clock clock) {
            this.ttlDays = settings.rejectTtlDays;
            this.clock = clock;
        }

        @Override
        public void open(OpenContext openContext) {
            MapStateDescriptor<Long, Boolean> d = new MapStateDescriptor<>("seen-lines", Types.LONG, Types.BOOLEAN);
            d.enableTimeToLive(StateTtlConfig.newBuilder(Duration.ofDays(ttlDays)).build());
            seenLines = getRuntimeContext().getMapState(d);
        }

        @Override
        public void processElement(Reject r, Context ctx, Collector<FindingUpdate> out) throws Exception {
            if (r.sourceFile != null && r.lineNo != null) {
                if (seenLines.contains(r.lineNo)) {
                    return;
                }
                seenLines.put(r.lineNo, Boolean.TRUE);
            }
            String refType = r.source.startsWith("usage") ? "usage" : r.source;
            String ref = (r.sourceFile != null ? r.sourceFile : r.source) + ":"
                    + (r.lineNo != null ? Long.toString(r.lineNo) : "@" + r.arrivedMs);
            Finding f = Findings.create(Findings.PARSE_REJECT, refType, ref, r.arrivedMs, clock.nowMs());
            f.sourceFile = r.sourceFile;
            f.neToken = r.neToken;
            f.stream = r.source;
            f.detail.put("source", r.source);
            f.detail.put("reason", String.valueOf(r.reason));
            if (r.lineNo != null) {
                f.detail.put("line_no", Long.toString(r.lineNo));
            }
            out.collect(Findings.opened(f));
        }
    }

    /**
     * SETTLEMENT_MISMATCH。キーは 相手・日。その中で サービス・rating_group ごとに合計を持つ。
     *
     * <ul>
     * <li>こちらの利用(再送を除いたもの)が届くたびに件数と金額を足し込む。
     * <li>精算の行が届いたら比べる。同じ (サービス, rating_group) の行が複数あれば合計する。
     *     同じファイルの同じ行番号がもう一度届いたら再送として捨てる。
     *     行番号の無い記録(古い形)は再送と区別できないので、合計せずに後の値で置き換える。
     * <li>精算ファイルの末尾行が届いたら(その相手・その日のファイルを読み終えた)、行の無かった
     *     (サービス, rating_group) を「相手の申告 0件 0円」として比べる。相手が行を落としても見える。
     * <li>あとから利用や行が届いたら、比べ直して同じ finding を訂正か解消する。
     * </ul>
     */
    public static class SettlementChecks extends KeyedProcessFunction<String, SettleEvent, FindingUpdate> {
        private static final long serialVersionUID = 1L;

        /** こちらの合計と、相手の言い分。 */
        public static class Totals {
            public long count;
            public BigDecimal amount = BigDecimal.ZERO;
            public boolean hasLine;
            public String partnerId;
            public String usageDate;
            public String service;
            public String ratingGroup;
            public long partnerCount;
            public BigDecimal partnerAmount = BigDecimal.ZERO;
            public String sourceFile;
            /** こちらが退けた相手先の記録(取り込みで読めなかった行)の件数と、読めた課金額の合計。 */
            public long rejectedCount;
            public BigDecimal rejectedAmount = BigDecimal.ZERO;
            /** 足し込んだ行(ファイル名 # 行番号)。再送を除くため。 */
            public List<String> lines = new ArrayList<>();
            /** いま finding を出しているか、そのときの差。 */
            public boolean reported;
            public BigDecimal reportedDelta;
            public long reportedCountDiff;

            public Totals() {}
        }

        private final long ttlDays;
        private final Clock clock;
        private transient MapState<String, Totals> totals;
        private transient ValueState<String> closedBy;

        public SettlementChecks(ChecksSettings settings, Clock clock) {
            this.ttlDays = settings.settlementTtlDays;
            this.clock = clock;
        }

        @Override
        public void open(OpenContext openContext) {
            StateTtlConfig ttl = StateTtlConfig.newBuilder(Duration.ofDays(ttlDays)).build();
            MapStateDescriptor<String, Totals> d =
                    new MapStateDescriptor<>("totals", Types.STRING, TypeInformation.of(Totals.class));
            d.enableTimeToLive(ttl);
            totals = getRuntimeContext().getMapState(d);
            ValueStateDescriptor<String> c = new ValueStateDescriptor<>("closed-by", Types.STRING);
            c.enableTimeToLive(ttl);
            closedBy = getRuntimeContext().getState(c);
        }

        @Override
        public void processElement(SettleEvent e, Context ctx, Collector<FindingUpdate> out) throws Exception {
            if (e.closedPartner != null) {
                if (closedBy.value() == null) {
                    closedBy.update(e.closedFile);
                }
                List<String> groups = new ArrayList<>();
                for (String g : totals.keys()) {
                    groups.add(g);
                }
                for (String g : groups) {
                    Totals t = totals.get(g);
                    evaluate(t, ctx.getCurrentKey() + "|" + g, e.closedFile, out);
                    totals.put(g, t);
                }
                return;
            }
            String group = e.group();
            Totals t = totals.get(group);
            if (t == null) {
                t = new Totals();
            }
            if (e.rejected != null) {
                Model.Reject r = e.rejected;
                String rejectId = r.sourceFile == null || r.lineNo == null ? null : "reject:" + r.sourceFile + "#" + r.lineNo;
                if (rejectId != null && t.lines.contains(rejectId)) {
                    return; // 同じ行の再送
                }
                if (rejectId != null) {
                    t.lines.add(rejectId);
                }
                t.rejectedCount++;
                t.rejectedAmount = t.rejectedAmount.add(Records.zeroIfNull(r.ratedAmount));
                if (t.partnerId == null) {
                    t.partnerId = r.partnerId;
                    t.usageDate = r.usageDate;
                    t.service = r.service;
                    t.ratingGroup = r.ratingGroup;
                }
                String closed = closedBy.value();
                if (t.hasLine || closed != null) {
                    evaluate(t, ctx.getCurrentKey() + "|" + group, closed, out);
                }
                totals.put(group, t);
                return;
            }
            if (e.usage != null) {
                t.count++;
                t.amount = t.amount.add(Records.zeroIfNull(e.usage.ratedAmount));
                if (t.partnerId == null) {
                    t.partnerId = e.usage.partnerId;
                    t.usageDate = e.usage.startTime.substring(0, 10);
                    t.service = e.usage.service;
                    t.ratingGroup = e.usage.ratingGroup;
                }
            } else {
                SettlementLine l = e.line;
                String lineId = l.lineNo == null ? null : l.sourceFile + "#" + l.lineNo;
                if (lineId != null && t.lines.contains(lineId)) {
                    return; // 同じ行の再送
                }
                if (lineId != null) {
                    t.lines.add(lineId);
                } else {
                    // 行番号の無い記録(古い形)。再送と別の行を区別できないので、足さずに置き換える(後の値が勝つ)。
                    // 足すと、再送のたびに相手の合計が増えて誤った finding になる。
                    t.lines.clear();
                    t.partnerCount = 0;
                    t.partnerAmount = BigDecimal.ZERO;
                }
                t.hasLine = true;
                t.partnerId = l.partnerId;
                t.usageDate = l.usageDate;
                t.service = l.service;
                t.ratingGroup = l.ratingGroup;
                t.partnerCount += l.recordCount;
                t.partnerAmount = t.partnerAmount.add(l.settledAmount);
                t.sourceFile = l.sourceFile;
            }
            String closed = closedBy.value();
            if (t.hasLine || closed != null) {
                evaluate(t, ctx.getCurrentKey() + "|" + group, closed, out);
            }
            totals.put(group, t);
        }

        /**
         * 額の許容幅: 相手先の額の 0.5%(端数の 1 銭は常に許す)。ローミングの精算は相手先の通貨(SDR)で計算して換算するので、
         * 為替と端数で額が日ごとにずれる(事業者の代わりでは ±0.4%)。件数が合っていて額の差がこの中なら、取り漏れではない。
         * 0.5% は仮の値。本番では相手先との取り決め(精算の契約の許容幅)で決める(docs/adr/0019-working-assumptions.md)。
         */
        static final BigDecimal AMOUNT_TOLERANCE = new BigDecimal("0.005");

        static BigDecimal amountTolerance(BigDecimal partnerAmount) {
            return partnerAmount.abs().multiply(AMOUNT_TOLERANCE).max(new BigDecimal("0.01"));
        }

        private void evaluate(Totals t, String ref, String closedFile, Collector<FindingUpdate> out) {
            // 差 = こちらの合計 − 相手の合計。負は、相手のほうが多い(こちらの取り漏れ)。
            // こちらが退けた相手先の記録も数に入れる(相手先は退けた行も精算に数える)。退けた行は PARSE_REJECT の側で見える
            BigDecimal delta = Findings.money(t.amount.add(t.rejectedAmount).subtract(t.partnerAmount));
            long countDiff = t.count + t.rejectedCount - t.partnerCount;
            // 件数は 1 件でも違えば不一致。額は、相手先の通貨(SDR)から換算した為替と端数のずれを許す(AMOUNT_TOLERANCE)
            boolean mismatch = countDiff != 0 || delta.abs().compareTo(amountTolerance(t.partnerAmount)) > 0;
            boolean same = mismatch == t.reported
                    && (!mismatch || (delta.compareTo(t.reportedDelta) == 0 && countDiff == t.reportedCountDiff));
            if (same) {
                return;
            }
            Finding f = Findings.create(Findings.SETTLEMENT_MISMATCH, "settlement", ref,
                    Records.dayStartMs(t.usageDate), clock.nowMs());
            f.partnerId = t.partnerId;
            f.service = t.service;
            f.ratingGroup = t.ratingGroup;
            f.sourceFile = t.sourceFile != null ? t.sourceFile : closedFile;
            f.expected = Findings.money(t.partnerAmount);
            f.actual = Findings.money(t.amount);
            f.delta = delta;
            f.detail.put("usage_date", t.usageDate);
            f.detail.put("our_count", Long.toString(t.count));
            f.detail.put("partner_count", Long.toString(t.partnerCount));
            f.detail.put("our_amount", t.amount.toPlainString());
            f.detail.put("partner_amount", t.partnerAmount.toPlainString());
            if (t.rejectedCount > 0) {
                f.detail.put("rejected_count", Long.toString(t.rejectedCount));
                f.detail.put("rejected_amount", t.rejectedAmount.toPlainString());
            }
            if (!t.hasLine) {
                f.detail.put("reason", "NO_SETTLEMENT_LINE");
            }
            if (!mismatch) {
                out.collect(Findings.resolved(f, t.reportedDelta));
            } else if (t.reported) {
                out.collect(Findings.revised(f, t.reportedDelta));
            } else {
                out.collect(Findings.opened(f));
            }
            t.reported = mismatch;
            t.reportedDelta = mismatch ? delta : null;
            t.reportedCountDiff = mismatch ? countDiff : 0;
        }
    }
}
