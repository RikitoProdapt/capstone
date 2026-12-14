package racopilot.pipeline.checks;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.apache.flink.api.common.functions.OpenContext;
import org.apache.flink.api.common.state.MapState;
import org.apache.flink.api.common.state.MapStateDescriptor;
import org.apache.flink.api.common.state.ValueState;
import org.apache.flink.api.common.state.ValueStateDescriptor;
import org.apache.flink.api.common.typeinfo.TypeInformation;
import org.apache.flink.api.common.typeinfo.Types;
import org.apache.flink.metrics.Counter;
import org.apache.flink.streaming.api.functions.co.KeyedBroadcastProcessFunction;
import org.apache.flink.util.Collector;
import org.apache.flink.util.OutputTag;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.Recharge;
import racopilot.pipeline.checks.Model.SubEvent;
import racopilot.pipeline.checks.Model.TariffTable;
import racopilot.pipeline.checks.Model.TariffVersion;
import racopilot.pipeline.checks.Model.Usage;
import racopilot.pipeline.checks.Rating.Verdict;
import racopilot.pipeline.common.Clock;

/**
 * 加入者ごとの検査。利用記録かチャージが届いたときに、その場で判定する。タイマーは使わない。
 *
 * <ul>
 * <li>再送の除去: 同じ record_id / recharge_id は捨てる(アラームにしない)。
 * <li>DUPLICATE_CHARGE: 同じサービス・開始時刻・量で別の record_id が既にある。
 * <li>UNRATED_USAGE / RATING_MISMATCH / INVALID_ZERO_RATING: 料金表(ブロードキャスト状態)と照合。
 * <li>RECHARGE_ARITHMETIC / BALANCE_CONTINUITY: チャージの計算と、前回のチャージからの残高のつながり。
 * </ul>
 *
 * <p>料金表にまだ無い tariff_id の利用は、すぐに UNRATED_USAGE として出し、記録を状態に持っておく。
 * あとで料金表が届いたら判定し直し、同じ finding_id で訂正か解消を出す(黙って落とさない、待って黙らない)。
 *
 * <p>残高のつながりは、チャージ R の直前のチャージを P として
 * 「P.balance_after − (P.ts, R.ts] の課金の合計 = R.balance_before」を確かめる。
 * 利用がチャージより後から届いた場合は、その利用が入る区間の判定をやり直し、訂正か解消を出す。
 *
 * <p>状態を残す長さ(保持期間)は、記録が書いている時刻ではなく「届いた時刻」で測る。
 * 届いた時刻は Kafka が記録に付けた時刻、基準は Flink のウォーターマーク(読んでいる全パーティションの
 * 届いた時刻のうち最も遅れているもの)で、記録が届いたときに読むだけ(タイマーは使わない)。
 * こうすると、止まっていたあとに何日分もまとめて読むときも、トピックごとに読む速さが違っても、
 * 突き合わせる相手がまだ読まれていないうちに状態を消すことがない。
 */
public class SubscriberChecks extends KeyedBroadcastProcessFunction<String, SubEvent, TariffVersion, FindingUpdate> {
    private static final long serialVersionUID = 1L;

    public static final MapStateDescriptor<String, TariffTable> TARIFFS =
            new MapStateDescriptor<>("tariffs", Types.STRING, TypeInformation.of(TariffTable.class));
    /** 再送を除いたあとの、相手(partner_id)つきの利用。精算の突き合わせに渡す。 */
    public static final OutputTag<Usage> PARTNER_USAGE = new OutputTag<>("partner-usage", TypeInformation.of(Usage.class));

    private static final MapStateDescriptor<String, Usage> PENDING =
            new MapStateDescriptor<>("pending-tariff", Types.STRING, TypeInformation.of(Usage.class));

    /** 残高の台帳の中のチャージ1件。 */
    public static class RechargePoint {
        public String rechargeId;
        public long tsMs;
        public BigDecimal before;
        public BigDecimal after;
        public String circle;
        public String channel;
        /** このチャージより後で、既に畳んだ課金の合計((ts, 畳んだ時刻] の分)。 */
        public BigDecimal carry = BigDecimal.ZERO;
        /** いま出している BALANCE_CONTINUITY の差額。出していなければ null。 */
        public BigDecimal reportedDelta;
        /** 保持期間より遅れて届いた。前後の課金を分けられないので、つながりの判定はしない。 */
        public boolean tooLate;
        /** 届いた時刻。 */
        public long arrivedMs;

        public RechargePoint() {}
    }

    /** 台帳の中の、同じ開始時刻の課金の合計。 */
    public static class LedgerEntry {
        public BigDecimal sum = BigDecimal.ZERO;
        /** 最後に足した記録が届いた時刻。 */
        public long arrivedMs;

        public LedgerEntry() {}
    }

    /** 加入者ごとの掃除の管理。 */
    public static class SubMeta {
        /** 前に掃除したときのウォーターマーク。 */
        public long lastPruneMs = Long.MIN_VALUE;
        /** ここまで(記録の時刻)の台帳は畳んである。 */
        public long frozenUntilMs = Long.MIN_VALUE;

        public SubMeta() {}
    }

    private final long retentionMs;
    private final Clock clock;

    private transient MapState<String, Long> seen;
    private transient MapState<String, Usage> fingerprints;
    private transient MapState<String, Usage> pending;
    private transient MapState<Long, RechargePoint> recharges;
    private transient MapState<Long, LedgerEntry> ledger;
    private transient ValueState<SubMeta> meta;
    private transient Counter resent;
    private transient Counter unverifiable;
    private transient Counter pendingExpired;
    private transient Counter lateUsage;
    /** いま処理している加入者。finding の sub_token に使う。 */
    private transient String currentKey;

    public SubscriberChecks(ChecksSettings settings, Clock clock) {
        this.retentionMs = settings.retentionMs();
        this.clock = clock;
    }

    @Override
    public void open(OpenContext openContext) {
        seen = getRuntimeContext().getMapState(new MapStateDescriptor<>("seen-ids", Types.STRING, Types.LONG));
        fingerprints = getRuntimeContext().getMapState(new MapStateDescriptor<>("fingerprints", Types.STRING, TypeInformation.of(Usage.class)));
        pending = getRuntimeContext().getMapState(PENDING);
        recharges = getRuntimeContext().getMapState(
                new MapStateDescriptor<>("recharges", Types.LONG, TypeInformation.of(RechargePoint.class)));
        ledger = getRuntimeContext().getMapState(new MapStateDescriptor<>("usage-ledger", Types.LONG, TypeInformation.of(LedgerEntry.class)));
        meta = getRuntimeContext().getState(new ValueStateDescriptor<>("meta", SubMeta.class));
        resent = getRuntimeContext().getMetricGroup().counter("resentDropped");
        unverifiable = getRuntimeContext().getMetricGroup().counter("balanceUnverifiable");
        pendingExpired = getRuntimeContext().getMetricGroup().counter("pendingTariffExpired");
        lateUsage = getRuntimeContext().getMetricGroup().counter("balanceLateUsage");
    }

    @Override
    public void processElement(SubEvent e, ReadOnlyContext ctx, Collector<FindingUpdate> out) throws Exception {
        currentKey = ctx.getCurrentKey();
        if (e.usage != null) {
            onUsage(e.usage, ctx, out);
        } else if (e.recharge != null) {
            onRecharge(e.recharge, ctx, out);
        }
    }

    /** この記録が届いた時刻。Kafka が付けた時刻。付いていない入力(テストの並び)では今の時刻。 */
    private long arrivedMs(ReadOnlyContext ctx) {
        Long ts = ctx.timestamp();
        return ts != null ? ts : clock.nowMs();
    }

    // --- 利用 ---

    private void onUsage(Usage u, ReadOnlyContext ctx, Collector<FindingUpdate> out) throws Exception {
        String id = "U:" + u.recordId;
        if (seen.contains(id)) {
            resent.inc();
            return;
        }
        long arrived = arrivedMs(ctx);
        seen.put(id, arrived);
        SubMeta m = meta();
        long now = clock.nowMs();

        // 重複課金
        String fp = u.service + "|" + u.startMs + "|" + u.quantity.stripTrailingZeros().toPlainString();
        Usage first = fingerprints.get(fp);
        u.arrivedMs = arrived;
        if (first == null) {
            fingerprints.put(fp, u);
        } else if (!first.recordId.equals(u.recordId)) {
            // どちらが元でどちらが重複かは、届いた順ではなくファイルの順で決める(まとめ読みでは届く順が入れ替わる)。
            Usage original = first;
            Usage copy = u;
            if (producedBefore(u, first)) {
                original = u;
                copy = first;
                fingerprints.put(fp, u);
            }
            Finding f = Findings.forUsage(Findings.DUPLICATE_CHARGE, copy, now);
            f.expected = BigDecimal.ZERO.setScale(2);
            f.actual = Findings.money(copy.ratedAmount);
            f.delta = Findings.money(copy.ratedAmount);
            f.detail.put("first_record_id", original.recordId);
            out.collect(Findings.opened(f));
        }

        if (u.partnerId != null) {
            ctx.output(PARTNER_USAGE, u);
        }

        // 残高の台帳
        if (u.ratedAmount != null && u.ratedAmount.signum() != 0) {
            Long next = ceilingRecharge(u.startMs);
            if (u.startMs <= m.frozenUntilMs && lowerRecharge(u.startMs) == null) {
                // 保持期間より遅れて届いた課金で、入る区間はもう畳んである。判定には使えない。
                lateUsage.inc();
            } else {
                LedgerEntry le = ledger.get(u.startMs);
                if (le == null) {
                    le = new LedgerEntry();
                }
                le.sum = le.sum.add(u.ratedAmount);
                le.arrivedMs = Math.max(le.arrivedMs, arrived);
                ledger.put(u.startMs, le);
                if (next != null) {
                    evaluateBalance(next, now, out);
                }
            }
        }

        // 料金
        Verdict v = Rating.judge(u, ctx.getBroadcastState(TARIFFS).get(u.tariffId));
        if (v.control != null) {
            out.collect(Findings.opened(ratingFinding(u, v, now)));
        }
        if (v.waitForTariff) {
            pending.put(u.recordId, u);
        }
        prune(m, ctx.currentWatermark());
    }

    /**
     * a が b より先に作られた記録か。同じ装置のファイルなら連番(同じファイルなら行番号)で分かる。
     * 分からないとき(装置が違う、連番が無い)は false を返し、先に届いたほうを元とする。
     */
    static boolean producedBefore(Usage a, Usage b) {
        if (a.neToken == null || !a.neToken.equals(b.neToken) || a.fileSeq == null || b.fileSeq == null) {
            return false;
        }
        if (!a.fileSeq.equals(b.fileSeq)) {
            return a.fileSeq < b.fileSeq;
        }
        return a.lineNo != null && b.lineNo != null && a.lineNo < b.lineNo;
    }

    private static Finding ratingFinding(Usage u, Verdict v, long now) {
        Finding f = Findings.forUsage(v.control, u, now);
        f.expected = v.expected;
        f.actual = Findings.money(u.ratedAmount);
        f.delta = v.delta;
        if (v.reason != null) {
            f.detail.put("reason", v.reason);
        }
        if (v.docVersion != null) {
            f.detail.put("doc_version", v.docVersion);
        }
        f.detail.put("quantity", u.quantity.toPlainString());
        return f;
    }

    // --- 料金表 ---

    @Override
    public void processBroadcastElement(TariffVersion tv, Context ctx, Collector<FindingUpdate> out) throws Exception {
        TariffTable table = ctx.getBroadcastState(TARIFFS).get(tv.tariffId);
        if (table == null) {
            table = new TariffTable();
        }
        table.put(tv);
        ctx.getBroadcastState(TARIFFS).put(tv.tariffId, table);

        // この料金表を待っていた利用を判定し直す。待っている記録があるキーだけを回る。
        final TariffTable current = table;
        final long now = clock.nowMs();
        ctx.applyToKeyedState(PENDING, (String key, MapState<String, Usage> waiting) -> {
            List<Usage> hits = new ArrayList<>();
            for (Usage u : waiting.values()) {
                if (tv.tariffId.equals(u.tariffId)) {
                    hits.add(u);
                }
            }
            for (Usage u : hits) {
                Verdict v = Rating.judge(u, current);
                if (v.waitForTariff) {
                    continue;
                }
                waiting.remove(u.recordId);
                if (Rating.UNRATED_USAGE.equals(v.control)) {
                    // 同じ finding の訂正(金額が分かった)
                    out.collect(Findings.revised(ratingFinding(u, v, now), null));
                } else {
                    Finding gone = Findings.forUsage(Rating.UNRATED_USAGE, u, now);
                    gone.expected = v.expected;
                    gone.actual = Findings.money(u.ratedAmount);
                    gone.detail.put("reason", "TARIFF_ARRIVED");
                    out.collect(Findings.resolved(gone, null));
                    if (v.control != null) {
                        out.collect(Findings.opened(ratingFinding(u, v, now)));
                    }
                }
            }
        });
    }

    // --- チャージ ---

    private void onRecharge(Recharge r, ReadOnlyContext ctx, Collector<FindingUpdate> out) throws Exception {
        String id = "R:" + r.rechargeId;
        if (seen.contains(id)) {
            resent.inc();
            return;
        }
        long arrived = arrivedMs(ctx);
        seen.put(id, arrived);
        SubMeta m = meta();
        long now = clock.nowMs();

        BigDecimal shouldBe = r.balanceBefore.add(r.amount);
        if (shouldBe.compareTo(r.balanceAfter) != 0) {
            Finding f = rechargeFinding(Findings.RECHARGE_ARITHMETIC, r.rechargeId, r.tsMs, r.circle, r.channel, now);
            f.expected = Findings.money(shouldBe);
            f.actual = Findings.money(r.balanceAfter);
            // 残高が本来より少なければ、加入者から取りすぎ(正)
            f.delta = Findings.money(shouldBe.subtract(r.balanceAfter));
            f.detail.put("amount", r.amount.toPlainString());
            f.detail.put("balance_before", r.balanceBefore.toPlainString());
            out.collect(Findings.opened(f));
        }

        long key = r.tsMs;
        while (recharges.contains(key)) {
            key++; // 同じ時刻のチャージが2件あるとき
        }
        RechargePoint p = new RechargePoint();
        p.rechargeId = r.rechargeId;
        p.tsMs = r.tsMs;
        p.before = r.balanceBefore;
        p.after = r.balanceAfter;
        p.circle = r.circle;
        p.channel = r.channel;
        p.tooLate = r.tsMs <= m.frozenUntilMs;
        p.arrivedMs = arrived;
        recharges.put(key, p);
        evaluateBalance(key, now, out);
        Long next = ceilingRecharge(key + 1);
        if (next != null) {
            // 直前のチャージが変わったので、次のチャージも判定し直す
            evaluateBalance(next, now, out);
        }
        prune(m, ctx.currentWatermark());
    }

    private Finding rechargeFinding(String control, String rechargeId, long tsMs, String circle, String channel, long now) {
        Finding f = Findings.create(control, "recharge", rechargeId, tsMs, now);
        f.subToken = currentKey;
        f.circle = circle;
        f.channel = channel;
        if (channel != null) {
            f.detail.put("channel", channel);
        }
        return f;
    }

    /** key のチャージについて、残高のつながりを判定する。結果が前と変わったときだけ出す。 */
    private void evaluateBalance(long key, long now, Collector<FindingUpdate> out) throws Exception {
        RechargePoint s = recharges.get(key);
        Long prevKey = lowerRecharge(key);
        BigDecimal target = null;
        BigDecimal expected = null;
        BigDecimal usageSum = null;
        RechargePoint p = prevKey == null ? null : recharges.get(prevKey);
        if (p == null) {
            // 比べる相手がない(最初のチャージか、相手はもう畳んだ)。出してある finding はそのままにする。
            return;
        }
        {
            if (s.tooLate || p.tooLate) {
                unverifiable.inc();
            } else {
                usageSum = p.carry;
                for (Map.Entry<Long, LedgerEntry> e : ledger.entries()) {
                    if (e.getKey() > prevKey && e.getKey() <= key) {
                        usageSum = usageSum.add(e.getValue().sum);
                    }
                }
                expected = p.after.subtract(usageSum);
                BigDecimal d = expected.subtract(s.before);
                target = d.signum() == 0 ? null : Findings.money(d);
            }
        }
        boolean same = target == null ? s.reportedDelta == null
                : s.reportedDelta != null && target.compareTo(s.reportedDelta) == 0;
        if (same) {
            return;
        }
        Finding f = rechargeFinding(Findings.BALANCE_CONTINUITY, s.rechargeId, s.tsMs, s.circle, s.channel, now);
        f.expected = Findings.money(expected);
        f.actual = Findings.money(s.before);
        f.detail.put("previous_recharge_id", p.rechargeId);
        if (usageSum != null) {
            f.detail.put("usage_sum", usageSum.toPlainString());
        }
        if (target != null) {
            // 残高が本来より少なければ、記録のない引き落としがある(取りすぎ、正)
            f.delta = target;
            out.collect(s.reportedDelta == null ? Findings.opened(f) : Findings.revised(f, s.reportedDelta));
        } else {
            f.delta = BigDecimal.ZERO.setScale(2);
            if (expected == null) {
                f.detail.put("reason", "UNVERIFIABLE_LATE_RECHARGE");
            }
            out.collect(Findings.resolved(f, s.reportedDelta));
        }
        s.reportedDelta = target;
        recharges.put(key, s);
    }

    /** key 以上で最も早いチャージ。 */
    private Long ceilingRecharge(long key) throws Exception {
        Long best = null;
        for (Long k : recharges.keys()) {
            if (k >= key && (best == null || k < best)) {
                best = k;
            }
        }
        return best;
    }

    /** key より前で最も遅いチャージ。 */
    private Long lowerRecharge(long key) throws Exception {
        Long best = null;
        for (Long k : recharges.keys()) {
            if (k < key && (best == null || k > best)) {
                best = k;
            }
        }
        return best;
    }

    // --- 掃除 ---

    private SubMeta meta() throws Exception {
        SubMeta m = meta.value();
        return m != null ? m : new SubMeta();
    }

    /**
     * 古い状態を消す。記録が届いたときにだけ行う(タイマーは使わない)。
     *
     * <p>「古い」は、届いた時刻がウォーターマーク − 保持期間 より前のもの。ウォーターマークは、読んでいる
     * 全パーティションが「届いた時刻」でそこまで進んだことを表すので、まとめ読みの途中で進みすぎることがない。
     * ウォーターマークがまだ無いとき(入力に時刻が付いていないとき)は何も消さない。
     */
    private void prune(SubMeta m, long watermark) throws Exception {
        if (watermark == Long.MIN_VALUE || watermark == Long.MAX_VALUE) {
            return;
        }
        if (m.lastPruneMs == Long.MIN_VALUE) {
            m.lastPruneMs = watermark;
            meta.update(m);
            return;
        }
        if (watermark - m.lastPruneMs < retentionMs / 8) {
            return;
        }
        long old = watermark - retentionMs;

        List<String> oldIds = new ArrayList<>();
        for (Map.Entry<String, Long> e : seen.entries()) {
            if (e.getValue() < old) {
                oldIds.add(e.getKey());
            }
        }
        for (String k : oldIds) {
            seen.remove(k);
        }

        List<String> oldFps = new ArrayList<>();
        for (Map.Entry<String, Usage> e : fingerprints.entries()) {
            if (e.getValue().arrivedMs < old) {
                oldFps.add(e.getKey());
            }
        }
        for (String k : oldFps) {
            fingerprints.remove(k);
        }

        List<String> oldPending = new ArrayList<>();
        for (Usage u : pending.values()) {
            if (u.arrivedMs < old) {
                oldPending.add(u.recordId);
            }
        }
        for (String k : oldPending) {
            pending.remove(k);
            pendingExpired.inc();
        }

        // 残高の台帳。畳んでよいのは、記録の時刻の順で見て「古いものだけが並んでいる」先頭の部分。
        // 最近届いた記録(チャージでも課金でも)より後の時刻のものは、まだ判定が変わりうるので残す。
        long horizon = Long.MAX_VALUE;
        long maxKey = Long.MIN_VALUE;
        List<Long> rechargeKeys = new ArrayList<>();
        for (Map.Entry<Long, RechargePoint> e : recharges.entries()) {
            rechargeKeys.add(e.getKey());
            maxKey = Math.max(maxKey, e.getKey());
            if (e.getValue().arrivedMs >= old) {
                horizon = Math.min(horizon, e.getKey() - 1);
            }
        }
        for (Map.Entry<Long, LedgerEntry> e : ledger.entries()) {
            maxKey = Math.max(maxKey, e.getKey());
            if (e.getValue().arrivedMs >= old) {
                horizon = Math.min(horizon, e.getKey() - 1);
            }
        }
        if (horizon == Long.MAX_VALUE) {
            horizon = maxKey;
        }
        if (horizon > m.frozenUntilMs) {
            // horizon 以前で最も新しいチャージを基準に残し、それより前は捨てる。
            // 基準より後で horizon 以前の課金は、基準の carry に畳む。
            Long base = null;
            for (Long k : rechargeKeys) {
                if (k <= horizon && (base == null || k > base)) {
                    base = k;
                }
            }
            RechargePoint basePoint = base == null ? null : recharges.get(base);
            for (Long k : rechargeKeys) {
                if (base != null && k < base) {
                    recharges.remove(k);
                }
            }
            List<Long> oldLedger = new ArrayList<>();
            for (Map.Entry<Long, LedgerEntry> e : ledger.entries()) {
                if (e.getKey() <= horizon) {
                    oldLedger.add(e.getKey());
                    if (basePoint != null && e.getKey() > base) {
                        basePoint.carry = basePoint.carry.add(e.getValue().sum);
                    }
                }
            }
            for (Long k : oldLedger) {
                ledger.remove(k);
            }
            if (basePoint != null) {
                recharges.put(base, basePoint);
            }
            m.frozenUntilMs = horizon;
        }
        m.lastPruneMs = watermark;
        meta.update(m);
    }
}
