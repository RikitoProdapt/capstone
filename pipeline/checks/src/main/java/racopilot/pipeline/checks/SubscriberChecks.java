package racopilot.pipeline.checks;

import java.math.BigDecimal;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.apache.flink.api.common.functions.OpenContext;
import org.apache.flink.api.common.state.ListState;
import org.apache.flink.api.common.state.ListStateDescriptor;
import org.apache.flink.api.common.state.MapState;
import org.apache.flink.api.common.state.MapStateDescriptor;
import org.apache.flink.api.common.state.StateTtlConfig;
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
import racopilot.pipeline.common.Hashing;

/**
 * 加入者ごとの検査。利用記録かチャージが届いたときに、その場で判定する。残高のつながりだけは、入力の進み具合を待つ
 * (下の「残高のつながり」)。
 *
 * <p><b>持つ状態</b>(ADR 0011)。記録ごとに「何のために、いつまで要るか」で持つ長さを分け、要らなくなったものは捨てる。
 * 再送の確かめ・重複課金の fingerprint ・残高の ledger entry は、窓(subscriberWindowMinutes。届いた時刻で測る)の間だけ持つ。
 * 正常と判定した利用の中身は持たない。料金の finding を出した利用だけ、解消・訂正のために持つ(解消したら捨てる)。
 * 窓より遅れて届いた記録は、流れの中の検査には反映されない。
 *
 * <ul>
 * <li>再送の除去: 窓の中で同じ record_id / recharge_id は捨てる(アラームにしない)。利用は重複課金の fingerprint の項目
 * (元と複製の ID)で見分ける。チャージの ID は hash(8バイト)で持つ。
 * <li>DUPLICATE_CHARGE: 同じサービス・開始時刻・量で別の record_id が既にある。
 * <li>UNRATED_USAGE / RATING_MISMATCH / INVALID_ZERO_RATING: 料金表(ブロードキャスト状態)と照合。
 * <li>RECHARGE_ARITHMETIC / BALANCE_CONTINUITY: チャージの計算と、前回のチャージからの残高のつながり。
 * </ul>
 *
 * <p><b>料金表との順序</b>。利用は届いたときの料金表で判定する。あとから料金表の版が届いたら、
 * (1) finding を出している利用(状態にある)は、ここで判定し直す。(2) 正常と判定して捨てた利用は、流し直しの係が ClickHouse から
 * 引いて ra.rerate に流し直し、ここで判定し直す。どちらも、結果が変わったものだけ同じ finding_id で訂正・解消・出し直しをする。
 * 料金表と利用のどちらが先に届いても、最後の結果は同じになる。
 *
 * <p><b>残高のつながり</b>。チャージ R の直前のチャージを P として
 * 「P.balance_after − (P.ts, R.ts] の課金の合計 = R.balance_before」を確かめる。
 * R の判定は、R より前に届いた記録(Kafka の時刻が R 以下)を全パーティションで読み終えてから行う
 * (ウォーターマークが R の届いた時刻に達したときのイベント時刻のタイマー)。まとめ読みでチャージのトピックだけが
 * 先に読まれても、まだ読まれていない利用を「無い」と見て鳴らさない。
 * 利用がチャージより後から届いた場合は、その利用が入る区間の判定をやり直し、訂正か解消を出す。
 * 各チャージは直前のチャージからの区間の課金の合計(between)を持ち、利用はその合計に足すだけにする。
 * 前後のチャージは SubMeta のキーの一覧から探す(MapState を全部読まない)。
 * 同じ時刻(ミリ秒)のチャージが複数あるときは、届いた順ではなく中身(balance_before の小さい順)で並べる。
 *
 * <p><b>状態を残す長さ</b>(窓)は、記録が書いている時刻ではなく「届いた時刻」で測る。
 * 届いた時刻は Kafka が記録に付けた時刻、基準は Flink のウォーターマーク(ra.usage と ra.recharge の
 * 全パーティションの届いた時刻のうち最も遅れているもの)で、記録が届いたときに読むだけ(掃除にタイマーは使わない)。
 * 止まっていたあとに何日分もまとめて読むときも、トピックごとに読む速さが違っても、
 * 突き合わせる相手がまだ読まれていないうちに状態を消すことがない。
 *
 * <p>記録が来なくなった加入者の状態は、実時間の TTL(stateTtlDays、窓の2倍以上)で消える。
 * TTL は「このジョブが最後に書いてからの実時間」で項目ごとに切れる。台帳の一部だけが消えた状態で判定しないよう、
 * 台帳の最も古い項目が TTL に達した加入者は、次の記録が届いたときに状態を全部捨ててから処理する。
 * 入力が進んでいるかぎり、項目は窓(届いた時刻で測る)で先に消えるので、TTL に達するのは
 * 記録の来なくなった加入者だけで、窓の中の結果は変わらない。
 * 入力の進み具合が TTL より長く止まったとき(記録の来ないパーティションがある)は、動いている加入者の台帳も
 * TTL ごとに捨てられ、その区間の残高の検査が1回抜ける(誤った finding は出ない)。
 */
public class SubscriberChecks extends KeyedBroadcastProcessFunction<String, SubEvent, TariffVersion, FindingUpdate> {
    private static final long serialVersionUID = 1L;

    public static final MapStateDescriptor<String, TariffTable> TARIFFS =
            new MapStateDescriptor<>("tariffs", Types.STRING, TypeInformation.of(TariffTable.class));
    /** 再送を除いたあとの、相手(partner_id)つきの利用。精算の突き合わせに渡す。 */
    public static final OutputTag<Usage> PARTNER_USAGE = new OutputTag<>("partner-usage", TypeInformation.of(Usage.class));

    /** チャージの並びのキー = 時刻(ミリ秒)× SLOTS + 同じ時刻の中の順番。 */
    static final long SLOTS = 1000L;

    /**
     * 重複課金の fingerprint の元の記録と、同じ fingerprint で届いた複製の ID。再送の確かめにも使う: 再送は ID も fingerprint も同じなので、
     * この項目の ID(元か複製)と同じなら再送(利用の ID を別に持たない)。
     * どちらが元かを決めるのに要るものだけを持つ(利用の中身は持たない)。
     * 複製は同じ出来事の記録なので、サービス・料金・場所などの軸は、後から届いた相手の記録と同じものを使う。
     */
    public static class FpEntry {
        public String recordId;
        public String sourceFile;
        public String neToken;
        /** null 可。 */
        public Long fileSeq;
        /** null 可。 */
        public Long lineNo;
        /** null は未課金。 */
        public BigDecimal ratedAmount;
        /** 同じ fingerprint で届いた複製の ID の hash(複製はまれなので、ふつうは空)。 */
        public long[] copyIds = new long[0];
        /** この fingerprint の記録(元か複製)が最後に届いた時刻。窓で捨てるのに使う。 */
        public long arrivedMs;

        public FpEntry() {}

        boolean has(long idKey) {
            if (hash64(recordId) == idKey) {
                return true;
            }
            for (long c : copyIds) {
                if (c == idKey) {
                    return true;
                }
            }
            return false;
        }

        static FpEntry of(Usage u) {
            FpEntry e = new FpEntry();
            e.recordId = u.recordId;
            e.sourceFile = u.sourceFile;
            e.neToken = u.neToken;
            e.fileSeq = u.fileSeq;
            e.lineNo = u.lineNo;
            e.ratedAmount = u.ratedAmount;
            e.arrivedMs = u.arrivedMs;
            return e;
        }

        /** この記録の利用。ID とファイルの位置と金額はこの記録のもの、ほかの軸は同じ出来事の記録 same から取る。 */
        Usage asUsage(Usage same) {
            Usage c = forState(same);
            c.subToken = same.subToken;
            c.recordId = recordId;
            c.sourceFile = sourceFile;
            c.neToken = neToken;
            c.fileSeq = fileSeq;
            c.lineNo = lineNo;
            c.ratedAmount = ratedAmount;
            c.arrivedMs = arrivedMs;
            return c;
        }
    }

    /** 料金の finding を出している利用1件と、いま出している判定。 */
    public static class UsageEntry {
        public Usage usage;
        /** いま出している料金系の control。出していなければ null。 */
        public String control;
        public BigDecimal delta;
        public String reason;

        public UsageEntry() {}
    }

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
        /**
         * 直前のチャージ(無ければ台帳の始め)からこのチャージまでの区間 (前の ts, ts] にある、台帳に残っている課金の合計。
         * 同じ時刻のチャージの2件目以降は区間が空なので 0。台帳と同時に書き換える。null は、まだ数えていない(前の版の状態)。
         */
        public BigDecimal between;
        /**
         * 残高のつながりを判定してよい(このチャージより前に届いた記録を、全パーティションで読み終えた)。
         * それまでは区間の合計を足すだけで、判定しない。
         */
        public boolean released;
        /** いま出している BALANCE_CONTINUITY の差額。出していなければ null。 */
        public BigDecimal reportedDelta;
        /** 窓より遅れて届いた。前後の課金を分けられないので、つながりの判定はしない。 */
        public boolean tooLate;
        /** 届いた時刻。 */
        public long arrivedMs;
        /** このジョブが処理した時刻(実時間)。TTL の判定に使う。 */
        public long seenMs;
        /** いま出している BALANCE_CONTINUITY の比べた相手(直前のチャージ)の時刻と ID と、区間の課金の合計。出していなければ使わない。 */
        public long prevTsMs;
        public String prevRechargeId;
        public BigDecimal usageSum;

        public RechargePoint() {}
    }

    /**
     * 台帳の課金1件。加入者ごとの並び(ListState)に追記する(読まずに足せる。課金ごとに RocksDB の項目を作らない)。
     * 同じ開始時刻の課金が複数あれば、そのまま複数の行になる(使う側は時刻の範囲で足し合わせる)。
     */
    public static class LedgerRow {
        public long startMs;
        public BigDecimal amount;
        /** 届いた時刻。 */
        public long arrivedMs;
        /** このジョブが処理した時刻(実時間)。TTL の判定に使う。 */
        public long seenMs;

        public LedgerRow() {}

        static LedgerRow of(long startMs, BigDecimal amount, long arrivedMs, long seenMs) {
            LedgerRow r = new LedgerRow();
            r.startMs = startMs;
            r.amount = amount;
            r.arrivedMs = arrivedMs;
            r.seenMs = seenMs;
            return r;
        }
    }

    /** 前の版の台帳(同じ開始時刻の課金の合計を、開始時刻ごとの項目に持っていた)。チェックポイントから戻したときの移し替えにだけ使う。 */
    public static class LedgerEntry {
        public BigDecimal sum = BigDecimal.ZERO;
        /** 最後に足した記録が届いた時刻。 */
        public long arrivedMs;
        /** 最後に足した記録を、このジョブが処理した時刻(実時間)。TTL の判定に使う。 */
        public long seenMs;

        public LedgerEntry() {}
    }

    /** 加入者ごとの掃除の管理。 */
    public static class SubMeta {
        /** 前に掃除したときのウォーターマーク。 */
        public long lastPruneMs = Long.MIN_VALUE;
        /** ここまで(記録の時刻)の台帳は畳んである。 */
        public long frozenUntilMs = Long.MIN_VALUE;
        /** 畳んだ範囲に、BALANCE_CONTINUITY を出したままのチャージがある(openBreaks が空でない)。 */
        public boolean foldedBreaks;
        /**
         * 残高の台帳にある項目(課金の合計、基準以外のチャージ)のうち、最も前にこのジョブが処理したものの時刻(実時間)。
         * Kafka の時刻ではない: 古い記録をまとめて読み直すときに、読んだばかりの状態を捨てないため。
         */
        public long oldestSeenMs = Long.MAX_VALUE;
        /**
         * 残高の台帳にあるチャージのキー(recharges のキー)を小さい順に並べたもの。前後のチャージを探すのに使う
         * (MapState を全部読まずに済ませるため)。null は、まだ作っていない(前の版の状態)。
         */
        public long[] rechargeKeys;
        /**
         * rechargeKeys の同じ位置のチャージが届いた時刻と、このジョブが処理した時刻。掃除(prune)で、チャージを1件ずつ
         * 読まずに「どこまで畳めるか」と TTL の判定を決めるために持つ。null は、まだ作っていない(前の版の状態)。
         */
        public long[] rechargeArrived;
        public long[] rechargeSeen;
        /** まだ判定を待っているチャージのキー(小さい順)。 */
        public long[] pendingKeys;
        /**
         * pendingKeys の同じ位置のチャージが届いた時刻。タイマーで、時刻の来たものだけを状態から読むために持つ
         * (待っているチャージを全部読み直すと、待ちが積もったときに読み出しが待ちの数の2乗で増える)。
         * null は、まだ作っていない(前の版の状態)。
         */
        public long[] pendingArrived;
        /**
         * いま立てている判定待ちのタイマーの時刻(いちばん早い待ちの届いた時刻)。無ければ Long.MIN_VALUE。
         * タイマーは加入者ごとに1つだけ立てる(チャージごとに立てると、溜まりを読むときに待ちの数だけ積もる)。
         */
        public long timerMs = Long.MIN_VALUE;
        /** 台帳を並び(LedgerRow)で持っている。false は前の版の状態で、初めて触ったときに移し替える。 */
        public boolean ledgerRows;
        /**
         * ledger の行のうち、最も前に届いた時刻と、最も前に処理した時刻。掃除で、ledger を読まずに「畳めるものが無い」と
         * 分かるために持つ。行が無ければ Long.MAX_VALUE。Long.MIN_VALUE は、まだ数えていない(読んで数える)。
         */
        public long ledgerOldestArrived = Long.MIN_VALUE;
        public long ledgerOldestSeen = Long.MIN_VALUE;
        /** 最後のチャージより後の時刻の課金の合計(どのチャージの区間にも入っていない分)。null は、まだ数えていない。 */
        public BigDecimal tailSum;
        /** tailSum に入っている課金の、最も後の時刻。 */
        public long tailMaxMs = Long.MIN_VALUE;
        /**
         * 区間の合計(between と tailSum)を台帳から作り直す要がある。遅れたチャージ(後ろにもう課金かチャージがある)が届くと立つ。
         * その場で台帳を読まず、判定の前(onTimer)に 1 回だけ作り直す。同じ加入者に遅れたチャージがまとめて届いても、
         * 台帳を読むのはタイマーごとに 1 回になる(1 件ごとに読むと、まとめて送り直されたときに検査が止まった。2026-12-15)。
         */
        public boolean betweenStale;
        /** 区間を作り直す前に届いた課金で、判定し直しを待っているチャージのキー(作り直した後に判定する)。 */
        public long[] reevalKeys;

        public SubMeta() {}
    }

    private final long windowMs;
    private final long retentionMs;
    private final long stateTtlMs;
    private final Clock clock;

    /** 窓の中で見た recharge_id の hash → 届いた時刻。 */
    private transient MapState<Long, Long> seenRecharges;
    /** 料金の finding を出している利用(record_id →)。解消したら捨てる。 */
    private transient MapState<String, UsageEntry> flagged;
    /** 重複課金の fingerprint の hash → 元の記録。窓の間だけ。 */
    private transient MapState<Long, FpEntry> fingerprints;
    private transient MapState<Long, RechargePoint> recharges;
    /**
     * 畳んだ範囲にあって、BALANCE_CONTINUITY を出したままのチャージ(キーは recharges と同じ)。窓より遅れて届いた課金は
     * 台帳に入れられないが、その課金が入る区間のチャージの差額は、課金の分だけ正しく直せる(直さないと、誤った finding が残る)。
     */
    private transient MapState<Long, RechargePoint> openBreaks;
    private transient ListState<LedgerRow> ledger;
    /** 前の版の台帳。移し替えにだけ使う。 */
    private transient MapState<Long, LedgerEntry> oldLedger;
    private transient ValueState<SubMeta> meta;
    private transient MapStateDescriptor<String, UsageEntry> flaggedDescriptor;
    private transient Counter resent;
    private transient Counter unverifiable;
    private transient Counter lateUsage;
    private transient Counter stateExpired;
    /** いま処理している加入者。finding の sub_token に使う。 */
    private transient String currentKey;

    public SubscriberChecks(ChecksSettings settings, Clock clock) {
        this.windowMs = settings.subscriberWindowMs();
        this.retentionMs = settings.retentionMs();
        this.stateTtlMs = settings.stateTtlMs();
        this.clock = clock;
    }

    @Override
    public void open(OpenContext openContext) {
        // 実時間の TTL は片付けのためだけ。判定に使う期限(stateTtlMs)より1日長くし、判定より先に切れないようにする。
        StateTtlConfig ttl = StateTtlConfig.newBuilder(Duration.ofMillis(stateTtlMs + 86_400_000L)).build();
        // 1件ごとに持つもの(チャージの再送の確かめ、重複の fingerprint。利用の再送の確かめは fingerprint の項目で行う)は、窓で要らなくなる。窓で捨てる作業(prune)は、その加入者に次の記録が
        // 届いたときにしか動かないので、それだけだと記録の来ない加入者の分が上の TTL(30 日)まで残る。項目ごとの実時間の TTL を
        // 窓の2倍にして、加入者に記録が来なくても RocksDB の整理(compaction)で捨てる。2倍は、届いた時刻(窓の基準)と実時間の
        // ずれの余裕。溜まりを読むときは届いた時刻が実時間より速く進むので、TTL のほうが遅く切れる(早く捨てて見落とすことはない)。
        StateTtlConfig windowTtl = StateTtlConfig.newBuilder(Duration.ofMillis(2 * windowMs)).build();
        // 名前は前の版(中身を持っていた状態)と分ける。前の版のチェックポイントから戻しても、古い形の状態は読まない。
        MapStateDescriptor<Long, Long> seenD = new MapStateDescriptor<>("seen-recharge-ids", Types.LONG, Types.LONG);
        flaggedDescriptor = new MapStateDescriptor<>("flagged-usages", Types.STRING, TypeInformation.of(UsageEntry.class));
        MapStateDescriptor<Long, FpEntry> fpD =
                new MapStateDescriptor<>("fingerprint-entries", Types.LONG, TypeInformation.of(FpEntry.class));
        MapStateDescriptor<Long, RechargePoint> rcD =
                new MapStateDescriptor<>("recharges", Types.LONG, TypeInformation.of(RechargePoint.class));
        MapStateDescriptor<Long, RechargePoint> breaksD =
                new MapStateDescriptor<>("folded-open-breaks", Types.LONG, TypeInformation.of(RechargePoint.class));
        ListStateDescriptor<LedgerRow> ledgerD =
                new ListStateDescriptor<>("usage-ledger-rows", TypeInformation.of(LedgerRow.class));
        MapStateDescriptor<Long, LedgerEntry> oldLedgerD =
                new MapStateDescriptor<>("usage-ledger", Types.LONG, TypeInformation.of(LedgerEntry.class));
        ValueStateDescriptor<SubMeta> metaD = new ValueStateDescriptor<>("meta", SubMeta.class);
        seenD.enableTimeToLive(windowTtl);
        flaggedDescriptor.enableTimeToLive(ttl);
        fpD.enableTimeToLive(windowTtl);
        rcD.enableTimeToLive(ttl);
        breaksD.enableTimeToLive(ttl);
        ledgerD.enableTimeToLive(ttl);
        oldLedgerD.enableTimeToLive(ttl);
        metaD.enableTimeToLive(ttl);
        seenRecharges = getRuntimeContext().getMapState(seenD);
        flagged = getRuntimeContext().getMapState(flaggedDescriptor);
        fingerprints = getRuntimeContext().getMapState(fpD);
        recharges = getRuntimeContext().getMapState(rcD);
        openBreaks = getRuntimeContext().getMapState(breaksD);
        ledger = getRuntimeContext().getListState(ledgerD);
        oldLedger = getRuntimeContext().getMapState(oldLedgerD);
        meta = getRuntimeContext().getState(metaD);
        resent = getRuntimeContext().getMetricGroup().counter("resentDropped");
        unverifiable = getRuntimeContext().getMetricGroup().counter("balanceUnverifiable");
        lateUsage = getRuntimeContext().getMetricGroup().counter("balanceLateUsage");
        stateExpired = getRuntimeContext().getMetricGroup().counter("subscriberStateExpired");
    }

    @Override
    public void processElement(SubEvent e, ReadOnlyContext ctx, Collector<FindingUpdate> out) throws Exception {
        currentKey = ctx.getCurrentKey();
        long now = clock.nowMs();
        SubMeta m = meta.value();
        if (m == null) {
            m = newMeta();
        } else if (m.oldestSeenMs != Long.MAX_VALUE && now - m.oldestSeenMs >= stateTtlMs) {
            // 台帳の項目が TTL に達した(長く記録の無かった加入者)。課金やチャージの一部だけが消えた台帳で
            // 判定すると誤った finding になるので、全部捨ててから始める。
            seenRecharges.clear();
            flagged.clear();
            fingerprints.clear();
            recharges.clear();
            openBreaks.clear();
            ledger.clear();
            oldLedger.clear();
            m = newMeta();
            meta.update(m);
            stateExpired.inc();
        } else if (!m.ledgerRows) {
            migrateLedger(m);
        }
        if (m.rechargeKeys == null) {
            // 前の版の状態。チャージのキーの一覧と区間の合計を、一度だけ作る。前の版はその場で判定していたので、
            // 既にあるチャージは判定済みとする。
            List<Long> keys = new ArrayList<>();
            for (Long k : recharges.keys()) {
                keys.add(k);
            }
            rebuildBetween(m, keys.stream().mapToLong(Long::longValue).sorted().toArray(), rows());
            for (long k : m.rechargeKeys) {
                RechargePoint p = recharges.get(k);
                p.released = true;
                recharges.put(k, p);
            }
            m.pendingKeys = new long[0];
            m.pendingArrived = new long[0];
            meta.update(m);
        } else {
            fillPendingArrived(m);
            fillRechargeTimes(m);
        }
        Long ts = ctx.timestamp();
        // この記録が届いた時刻。Kafka が付けた時刻。付いていない入力(テストの並び)では今の時刻。
        long arrived = ts != null ? ts : now;
        if (e.rerate) {
            onRerate(e.usage, m, now, ctx, out);
        } else if (e.unreadable) {
            onUnreadable(e.usage, m, arrived, now, ctx, out);
        } else if (e.usage != null) {
            onUsage(e.usage, m, arrived, now, ctx, out);
        } else if (e.recharge != null) {
            onRecharge(e.recharge, m, arrived, now, ctx, out);
        }
    }

    // --- 利用 ---

    private void onUsage(Usage u, SubMeta m, long arrived, long now, ReadOnlyContext ctx, Collector<FindingUpdate> out)
            throws Exception {
        long idKey = hash64(u.recordId);
        long fp = hash64(fingerprint(u));
        FpEntry first = fingerprints.get(fp);
        if (first != null && first.has(idKey)) {
            resent.inc(); // 再送(同じ ID、同じ fingerprint)
            return;
        }
        u.arrivedMs = arrived;

        // 重複課金
        if (first == null) {
            fingerprints.put(fp, FpEntry.of(u));
        } else {
            // どちらが元でどちらが重複かは、届いた順ではなくファイルの順で決める(まとめ読みでは届く順が入れ替わる)。
            Usage original = first.asUsage(u);
            original.subToken = currentKey;
            Usage copy = u;
            FpEntry kept = first;
            if (producedBefore(u, original)) {
                copy = original;
                original = u;
                kept = FpEntry.of(u);
                kept.copyIds = first.copyIds;
            }
            long[] ids = Arrays.copyOf(kept.copyIds, kept.copyIds.length + 1);
            ids[ids.length - 1] = hash64(copy.recordId);
            kept.copyIds = ids;
            kept.arrivedMs = Math.max(first.arrivedMs, arrived);
            fingerprints.put(fp, kept);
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

        addCharge(u, m, arrived, now, out);

        // 料金。正常なら中身は持たない(料金表が後から届いたら、流し直しで判定し直す)。
        UsageEntry entry = new UsageEntry();
        entry.usage = u;
        transition(entry, Rating.judge(u, ctx.getBroadcastState(TARIFFS).get(u.tariffId)), now, out);
        if (entry.control != null) {
            entry.usage = forState(u);
            flagged.put(u.recordId, entry);
        }
        prune(m, ctx.currentWatermark());
    }

    /**
     * 取り込みが退けた行の課金。事業者の課金システムは退けた行も課金しているので、残高の台帳にだけ入れる(料金や重複の判定は
     * できない。退けたことは PARSE_REJECT の側で見える)。同じ行の再送は、record_id で一度だけ入れる。
     */
    private void onUnreadable(Usage u, SubMeta m, long arrived, long now, ReadOnlyContext ctx,
            Collector<FindingUpdate> out) throws Exception {
        long idKey = hash64("unreadable:" + u.recordId);
        if (seenRecharges.contains(idKey)) {     // 届いた ID の窓(チャージと同じ入れ物、同じ TTL)
            resent.inc();
            return;
        }
        seenRecharges.put(idKey, arrived);
        m.oldestSeenMs = Math.min(m.oldestSeenMs, now);
        addCharge(u, m, arrived, now, out);
        prune(m, ctx.currentWatermark());
    }

    /** 残高の台帳に課金を足す。 */
    private void addCharge(Usage u, SubMeta m, long arrived, long now, Collector<FindingUpdate> out)
            throws Exception {
        if (u.ratedAmount != null && u.ratedAmount.signum() != 0) {
            if (u.startMs <= m.frozenUntilMs && lowerPoint(m, u.startMs * SLOTS) == null) {
                // 窓より遅れて届いた課金で、入る区間はもう畳んである。台帳には入れられない。
                // その区間のチャージに出したままの BALANCE_CONTINUITY があれば、差額をこの課金の分だけ直す。
                lateUsage.inc();
                correctFoldedBreak(m, u, arrived, now, out);
            } else {
                ledger.add(LedgerRow.of(u.startMs, u.ratedAmount, arrived, now));
                if (m.ledgerOldestArrived != Long.MIN_VALUE) {
                    m.ledgerOldestArrived = Math.min(m.ledgerOldestArrived, arrived);
                    m.ledgerOldestSeen = Math.min(m.ledgerOldestSeen, now);
                }
                m.oldestSeenMs = Math.min(m.oldestSeenMs, now);
                Found next = ceilingPoint(m, u.startMs * SLOTS);
                if (next != null) {
                    next.point.between = next.point.between.add(u.ratedAmount);
                    recharges.put(next.key, next.point);
                    // 判定を待っているチャージなら、待ちが明けたときにまとめて判定する。区間を作り直す前は判定しない
                    if (!m.betweenStale) {
                        evaluateBalance(m, next.key, next.point, now, out);
                    } else {
                        m.reevalKeys = addSorted(m.reevalKeys, next.key);
                    }
                } else {
                    m.tailSum = m.tailSum.add(u.ratedAmount);
                    m.tailMaxMs = Math.max(m.tailMaxMs, u.startMs);
                }
            }
        }
    }

    /**
     * 料金表の新しい版のために流し直された利用(ra.rerate)。料金の判定だけをし直し、前の判定(finding を出していれば状態にある。
     * 無ければ正常だった)との違いだけを出す。再送の確かめ、重複課金、残高の台帳には触れない(どれも届いたときに済んでいる)。
     */
    private void onRerate(Usage u, SubMeta m, long now, ReadOnlyContext ctx, Collector<FindingUpdate> out)
            throws Exception {
        UsageEntry entry = flagged.get(u.recordId);
        boolean held = entry != null;
        if (!held) {
            entry = new UsageEntry();
            entry.usage = u;
        } else {
            entry.usage.subToken = currentKey;
        }
        transition(entry, Rating.judge(entry.usage, ctx.getBroadcastState(TARIFFS).get(entry.usage.tariffId)), now, out);
        if (entry.control != null) {
            entry.usage = forState(entry.usage);
            flagged.put(u.recordId, entry);
        } else if (held) {
            flagged.remove(u.recordId);
        }
        meta.update(m);
    }

    /** ID や fingerprint の hash(SHA-256 の先頭8バイト)。1人の加入者の窓の中で重なる確率は無視できる。 */
    static long hash64(String s) {
        byte[] d = Hashing.sha256(s);
        long v = 0;
        for (int i = 0; i < 8; i++) {
            v = (v << 8) | (d[i] & 0xFF);
        }
        return v;
    }

    /**
     * 状態に置く利用。判定に使わない開始時刻の文字列(startMs がある)と、キーと同じ加入者(読むときにキーから戻す)は置かない。
     * 出力や side output に渡した記録を書き換えないよう、写しを作る。
     */
    private static Usage forState(Usage u) {
        Usage c = new Usage();
        c.recordId = u.recordId;
        c.circle = u.circle;
        c.service = u.service;
        c.ratingGroup = u.ratingGroup;
        c.startMs = u.startMs;
        c.quantity = u.quantity;
        c.cellCluster = u.cellCluster;
        c.tariffId = u.tariffId;
        c.ratedAmount = u.ratedAmount;
        c.partnerId = u.partnerId;
        c.neToken = u.neToken;
        c.sourceFile = u.sourceFile;
        c.fileSeq = u.fileSeq;
        c.lineNo = u.lineNo;
        c.arrivedMs = u.arrivedMs;
        return c;
    }

    /** 重複課金の fingerprint: サービス、開始時刻、量。 */
    private static String fingerprint(Usage u) {
        return u.service + "|" + u.startMs + "|" + u.quantity.stripTrailingZeros().toPlainString();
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

    /**
     * 料金の判定が v になった。前に出していた結果(entry)との違いだけを出し、entry を書き換える。
     * 同じ control のままなら訂正、control が無くなれば解消、別の control になれば解消してから出し直す。
     */
    private static void transition(UsageEntry entry, Verdict v, long now, Collector<FindingUpdate> out) {
        Usage u = entry.usage;
        String before = entry.control;
        boolean sameAmount = entry.delta == null ? v.delta == null : v.delta != null && entry.delta.compareTo(v.delta) == 0;
        if (Objects.equals(before, v.control) && sameAmount && Objects.equals(entry.reason, v.reason)) {
            return;
        }
        if (before != null && before.equals(v.control)) {
            out.collect(Findings.revised(ratingFinding(u, v, now), entry.delta));
        } else {
            if (before != null) {
                Finding gone = Findings.forUsage(before, u, now);
                gone.expected = v.expected;
                gone.actual = Findings.money(u.ratedAmount);
                gone.detail.put("reason", "TARIFF_ARRIVED");
                if (v.docVersion != null) {
                    gone.detail.put("doc_version", v.docVersion);
                }
                out.collect(Findings.resolved(gone, entry.delta));
            }
            if (v.control != null) {
                out.collect(Findings.opened(ratingFinding(u, v, now)));
            }
        }
        entry.control = v.control;
        entry.delta = v.control == null ? null : v.delta;
        entry.reason = v.control == null ? null : v.reason;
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

        // finding を出している利用のうち、このタリフで、この版の有効開始より後のものを判定し直す(状態にあるのは finding を
        // 出したものだけなので小さい)。正常と判定して捨てた利用は、流し直しの係が ra.rerate で流し直す(onRerate)。
        final TariffTable current = table;
        final long now = clock.nowMs();
        ctx.applyToKeyedState(flaggedDescriptor, (String key, MapState<String, UsageEntry> held) -> {
            List<UsageEntry> hits = new ArrayList<>();
            for (UsageEntry e : held.values()) {
                if (tv.tariffId.equals(e.usage.tariffId) && e.usage.startMs >= tv.effectiveFromMs) {
                    e.usage.subToken = key;
                    hits.add(e);
                }
            }
            for (UsageEntry e : hits) {
                String before = e.control;
                BigDecimal beforeDelta = e.delta;
                String beforeReason = e.reason;
                transition(e, Rating.judge(e.usage, current), now, out);
                if (e.control == null) {
                    held.remove(e.usage.recordId);
                } else if (!Objects.equals(before, e.control) || !Objects.equals(beforeDelta, e.delta)
                        || !Objects.equals(beforeReason, e.reason)) {
                    e.usage = forState(e.usage);
                    held.put(e.usage.recordId, e);
                }
            }
        });
    }

    // --- チャージ ---

    private void onRecharge(Recharge r, SubMeta m, long arrived, long now, ReadOnlyContext ctx,
            Collector<FindingUpdate> out) throws Exception {
        long idKey = hash64(r.rechargeId);
        if (seenRecharges.contains(idKey)) {
            resent.inc();
            return;
        }
        seenRecharges.put(idKey, arrived);
        m.oldestSeenMs = Math.min(m.oldestSeenMs, now);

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

        RechargePoint p = new RechargePoint();
        p.rechargeId = r.rechargeId;
        p.tsMs = r.tsMs;
        p.before = r.balanceBefore;
        p.after = r.balanceAfter;
        p.circle = r.circle;
        p.channel = r.channel;
        p.tooLate = r.tsMs <= m.frozenUntilMs;
        p.arrivedMs = arrived;
        p.seenMs = now;

        // 同じ時刻(ミリ秒)のチャージは、届いた順ではなく中身で並べる。
        // チャージは残高を増やすので、先のものほど balance_before が小さい。同じなら recharge_id の順。
        long first = r.tsMs * SLOTS;
        List<RechargePoint> sameTime = new ArrayList<>();
        for (long k = first; Arrays.binarySearch(m.rechargeKeys, k) >= 0; k++) {
            RechargePoint q = recharges.get(k);
            recharges.remove(k);
            dropKey(m, k);
            if (q != null) {
                sameTime.add(q);
            }
        }
        // 区間 (前の ts, ts] の合計は、同じ時刻の先頭が持つ。同じ時刻のものが無ければ、台帳から数えて、
        // 後ろのチャージの区間を (ts, 後ろの ts] に縮める。
        BigDecimal interval = BigDecimal.ZERO;
        for (RechargePoint q : sameTime) {
            interval = interval.add(q.between);
        }
        if (sameTime.isEmpty()) {
            Found prev = lowerPoint(m, first);
            Found next = ceilingPoint(m, first);
            if (next == null && r.tsMs >= m.tailMaxMs) {
                // 最も新しいチャージで、後ろの課金はどれもこの時刻以前(ふつうの届き方)。後ろの課金の合計がそのまま区間になる。
                interval = interval.add(m.tailSum);
                m.tailSum = BigDecimal.ZERO;
                m.tailMaxMs = Long.MIN_VALUE;
            } else {
                // 遅れて届いたチャージ。区間の分け直しは、判定の前に台帳から 1 回だけ作り直す(betweenStale)
                m.betweenStale = true;
            }
        }
        sameTime.add(p);
        sameTime.sort((a, b) -> {
            int c = a.before.compareTo(b.before);
            c = c != 0 ? c : a.after.compareTo(b.after);
            return c != 0 ? c : a.rechargeId.compareTo(b.rechargeId);
        });
        removePendingRange(m, first, first + SLOTS);
        for (int i = 0; i < sameTime.size(); i++) {
            RechargePoint q = sameTime.get(i);
            q.between = i == 0 ? interval : BigDecimal.ZERO;
            recharges.put(first + i, q);
            putKey(m, first + i, q.arrivedMs, q.seenMs);
            if (!q.released) {
                addPending(m, first + i, q.arrivedMs);
            }
        }
        // 残高のつながり(このチャージと、直前が変わる次のチャージ)は、このチャージより前に届いた記録を
        // 全パーティションで読み終えてから判定する(onTimer)。
        scheduleTimer(m, ctx.timerService());
        prune(m, ctx.currentWatermark());
    }

    /** 判定待ちのタイマーを、いちばん早い待ちの届いた時刻に1つだけ立てる。 */
    private static void scheduleTimer(SubMeta m, org.apache.flink.streaming.api.TimerService timers) {
        long earliest = Long.MAX_VALUE;
        for (long a : m.pendingArrived) {
            earliest = Math.min(earliest, a);
        }
        if (earliest == Long.MAX_VALUE || m.timerMs != Long.MIN_VALUE && m.timerMs <= earliest) {
            return; // 待ちが無いか、もっと早いタイマーが既に立っている
        }
        if (m.timerMs != Long.MIN_VALUE) {
            timers.deleteEventTimeTimer(m.timerMs);
        }
        timers.registerEventTimeTimer(earliest);
        m.timerMs = earliest;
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
    private void evaluateBalance(SubMeta m, long key, RechargePoint s, long now, Collector<FindingUpdate> out)
            throws Exception {
        if (s == null || !s.released) {
            return;
        }
        Found prev = lowerPoint(m, key);
        if (prev == null) {
            // 比べる相手がない(最初のチャージか、相手はもう畳んだ)。出してある finding はそのままにする。
            return;
        }
        long prevKey = prev.key;
        RechargePoint p = prev.point;
        BigDecimal target = null;
        BigDecimal expected = null;
        BigDecimal usageSum = null;
        if (s.tooLate || p.tooLate) {
            unverifiable.inc();
        } else {
            usageSum = p.carry.add(s.between);
            expected = p.after.subtract(usageSum);
            BigDecimal d = expected.subtract(s.before);
            target = d.signum() == 0 ? null : Findings.money(d);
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
        s.prevTsMs = p.tsMs;
        s.prevRechargeId = p.rechargeId;
        s.usageSum = usageSum;
        recharges.put(key, s);
        if (m.foldedBreaks) {
            openBreaks.remove(key); // 畳んだときの写しは古い。いまの判定はここで出した
        }
    }

    /**
     * 畳んだ範囲に窓より遅れて届いた課金 u を、その課金が入る区間 (直前のチャージ, チャージ] のチャージに出したままの
     * BALANCE_CONTINUITY に足す。差額は「本来の残高 - 記録の残高」で、区間の課金が増えた分だけ小さくなる。
     * 保持期間を過ぎてから届いた課金では直さない(その頃の記録はもう揃わないので、黙って解消しない)。
     */
    private void correctFoldedBreak(SubMeta m, Usage u, long arrived, long now, Collector<FindingUpdate> out)
            throws Exception {
        if (!m.foldedBreaks || arrived - u.startMs > retentionMs) {
            return;
        }
        Long hit = null;
        RechargePoint s = null;
        boolean any = false;
        for (Map.Entry<Long, RechargePoint> e : openBreaks.entries()) {
            any = true;
            RechargePoint q = e.getValue();
            // 前の版で出した finding は比べた相手を覚えていないので、区間が分からず直さない
            if (q.reportedDelta != null && q.prevRechargeId != null && q.prevTsMs < u.startMs && u.startMs <= q.tsMs && (hit == null || e.getKey() < hit)) {
                hit = e.getKey();
                s = q;
            }
        }
        if (!any) {
            m.foldedBreaks = false; // TTL で消えていた
            return;
        }
        if (s == null) {
            return;
        }
        BigDecimal usageSum = s.usageSum == null ? null : s.usageSum.add(u.ratedAmount);
        BigDecimal d = s.reportedDelta.subtract(u.ratedAmount);
        BigDecimal target = d.signum() == 0 ? null : Findings.money(d);
        Finding f = rechargeFinding(Findings.BALANCE_CONTINUITY, s.rechargeId, s.tsMs, s.circle, s.channel, now);
        f.actual = Findings.money(s.before);
        f.expected = Findings.money(s.before.add(d));
        f.detail.put("previous_recharge_id", s.prevRechargeId);
        if (usageSum != null) {
            f.detail.put("usage_sum", usageSum.toPlainString());
        }
        f.delta = target == null ? BigDecimal.ZERO.setScale(2) : target;
        out.collect(target == null ? Findings.resolved(f, s.reportedDelta) : Findings.revised(f, s.reportedDelta));
        s.reportedDelta = target;
        s.usageSum = usageSum;
        if (target == null) {
            openBreaks.remove(hit);
        } else {
            openBreaks.put(hit, s);
        }
        RechargePoint kept = recharges.get(hit); // 基準のチャージは畳んだあとも残っている。同じ値にそろえる
        if (kept != null) {
            kept.reportedDelta = target;
            kept.usageSum = usageSum;
            recharges.put(hit, kept);
        }
    }

    /**
     * 入力の進み具合(ウォーターマーク)が timestamp に達した: それより前に届いた記録は、全パーティションで読み終えた。
     * その時刻までに届いたチャージの判定を始め、直前が変わった次のチャージも判定し直す。
     */
    @Override
    public void onTimer(long timestamp, OnTimerContext ctx, Collector<FindingUpdate> out) throws Exception {
        currentKey = ctx.getCurrentKey();
        SubMeta m = meta.value();
        if (m == null) {
            return;
        }
        long now = clock.nowMs();
        if (m.betweenStale) {
            // 遅れたチャージで区間が変わった。作り直してから、待っている間に課金が届いたチャージを判定し直す
            fillRechargeTimes(m);
            rebuildBetween(m, m.rechargeKeys, rows());
            long[] waiting = m.reevalKeys == null ? new long[0] : m.reevalKeys;
            m.reevalKeys = null;
            for (long k : waiting) {
                if (Arrays.binarySearch(m.rechargeKeys, k) >= 0) {
                    evaluateBalance(m, k, recharges.get(k), now, out);
                }
            }
            meta.update(m);
        }
        if (m.pendingKeys == null || m.pendingKeys.length == 0) {
            if (m.timerMs != Long.MIN_VALUE && m.timerMs <= timestamp) {
                m.timerMs = Long.MIN_VALUE;
                meta.update(m);
            }
            return;
        }
        fillPendingArrived(m);
        fillRechargeTimes(m);
        if (m.timerMs <= timestamp) {
            m.timerMs = Long.MIN_VALUE; // いま鳴ったもの(前の版で立てた、チャージごとのタイマーのこともある)
        }
        // 届いた時刻が来たものだけを読む。まだのものは状態を読まずに飛ばす。
        long[] due = new long[m.pendingKeys.length];
        int n = 0;
        for (int i = 0; i < m.pendingKeys.length; i++) {
            if (m.pendingArrived[i] <= timestamp) {
                due[n++] = m.pendingKeys[i];
            }
        }
        for (int i = 0; i < n; i++) {
            long k = due[i];
            if (Arrays.binarySearch(m.pendingKeys, k) < 0) {
                // 前のチャージの判定の途中で、TTL で消えていたと分かった
                continue;
            }
            removePending(m, k);
            RechargePoint p = recharges.get(k);
            if (p == null) {
                continue;
            }
            p.released = true;
            recharges.put(k, p);
            evaluateBalance(m, k, p, now, out);
            Found next = ceilingPoint(m, k + 1);
            if (next != null) {
                evaluateBalance(m, next.key, next.point, now, out);
            }
        }
        scheduleTimer(m, ctx.timerService());
        meta.update(m);
    }

    /** 並んだ配列に値を足す(同じ値があれば足さない)。 */
    private static long[] addSorted(long[] a, long v) {
        if (a == null) {
            return new long[] {v};
        }
        int i = Arrays.binarySearch(a, v);
        if (i >= 0) {
            return a;
        }
        int at = -i - 1;
        long[] out = new long[a.length + 1];
        System.arraycopy(a, 0, out, 0, at);
        out[at] = v;
        System.arraycopy(a, at, out, at + 1, a.length - at);
        return out;
    }

    /** チャージのキーと、その中身。 */
    private static final class Found {
        final long key;
        final RechargePoint point;

        Found(long key, RechargePoint point) {
            this.key = key;
            this.point = point;
        }
    }

    /**
     * key 以上で最も早いチャージ。キーの一覧で探して1回だけ読む。TTL で消えていたキーは一覧から外して、次を探す。
     */
    private Found ceilingPoint(SubMeta m, long key) throws Exception {
        while (true) {
            int i = Arrays.binarySearch(m.rechargeKeys, key);
            i = i >= 0 ? i : -i - 1;
            if (i >= m.rechargeKeys.length) {
                return null;
            }
            long k = m.rechargeKeys[i];
            RechargePoint p = recharges.get(k);
            if (p != null) {
                return new Found(k, p);
            }
            dropKey(m, k);
            removePending(m, k);
        }
    }

    /** key より前で最も遅いチャージ。ceilingPoint と同じく1回だけ読む。 */
    private Found lowerPoint(SubMeta m, long key) throws Exception {
        while (true) {
            int i = Arrays.binarySearch(m.rechargeKeys, key);
            i = (i >= 0 ? i : -i - 1) - 1;
            if (i < 0) {
                return null;
            }
            long k = m.rechargeKeys[i];
            RechargePoint p = recharges.get(k);
            if (p != null) {
                return new Found(k, p);
            }
            dropKey(m, k);
            removePending(m, k);
        }
    }

    /** チャージのキーの一覧に加える(届いた時刻と処理した時刻も同じ位置に)。既にあれば時刻だけを書き換える。 */
    private static void putKey(SubMeta m, long k, long arrived, long seen) {
        int i = Arrays.binarySearch(m.rechargeKeys, k);
        if (i >= 0) {
            m.rechargeArrived[i] = arrived;
            m.rechargeSeen[i] = seen;
            return;
        }
        i = -i - 1;
        m.rechargeKeys = insertAt(m.rechargeKeys, i, k);
        m.rechargeArrived = insertAt(m.rechargeArrived, i, arrived);
        m.rechargeSeen = insertAt(m.rechargeSeen, i, seen);
    }

    private static void dropKey(SubMeta m, long k) {
        int i = Arrays.binarySearch(m.rechargeKeys, k);
        if (i >= 0) {
            m.rechargeKeys = removeAt(m.rechargeKeys, i);
            m.rechargeArrived = removeAt(m.rechargeArrived, i);
            m.rechargeSeen = removeAt(m.rechargeSeen, i);
        }
    }

    /** 前の版の状態(チャージの時刻を持っていない)なら、チャージを一度だけ読んで作る。 */
    private void fillRechargeTimes(SubMeta m) throws Exception {
        if (m.rechargeArrived != null && m.rechargeArrived.length == m.rechargeKeys.length
                && m.rechargeSeen != null && m.rechargeSeen.length == m.rechargeKeys.length) {
            return;
        }
        m.rechargeArrived = new long[m.rechargeKeys.length];
        m.rechargeSeen = new long[m.rechargeKeys.length];
        for (int i = 0; i < m.rechargeKeys.length; i++) {
            RechargePoint p = recharges.get(m.rechargeKeys[i]);
            m.rechargeArrived[i] = p == null ? Long.MIN_VALUE : p.arrivedMs;
            m.rechargeSeen[i] = p == null ? Long.MAX_VALUE : p.seenMs;
        }
    }

    /** 判定を待つチャージに加える。既にあれば、届いた時刻だけを書き換える。 */
    private static void addPending(SubMeta m, long k, long arrived) {
        int i = Arrays.binarySearch(m.pendingKeys, k);
        if (i >= 0) {
            m.pendingArrived[i] = arrived;
            return;
        }
        i = -i - 1;
        m.pendingKeys = insertAt(m.pendingKeys, i, k);
        m.pendingArrived = insertAt(m.pendingArrived, i, arrived);
    }

    private static void removePending(SubMeta m, long k) {
        int i = Arrays.binarySearch(m.pendingKeys, k);
        if (i >= 0) {
            m.pendingKeys = removeAt(m.pendingKeys, i);
            m.pendingArrived = removeAt(m.pendingArrived, i);
        }
    }

    /** from 以上 to 未満のキーを、判定を待つチャージから外す。 */
    private static void removePendingRange(SubMeta m, long from, long to) {
        int a = Arrays.binarySearch(m.pendingKeys, from);
        a = a >= 0 ? a : -a - 1;
        int b = a;
        while (b < m.pendingKeys.length && m.pendingKeys[b] < to) {
            b++;
        }
        if (b > a) {
            m.pendingKeys = cut(m.pendingKeys, a, b);
            m.pendingArrived = cut(m.pendingArrived, a, b);
        }
    }

    /** 前の版の状態(届いた時刻を持っていない)なら、待っているチャージを一度だけ読んで作る。 */
    private void fillPendingArrived(SubMeta m) throws Exception {
        if (m.pendingArrived != null && m.pendingArrived.length == m.pendingKeys.length) {
            return;
        }
        m.pendingArrived = new long[m.pendingKeys.length];
        for (int i = 0; i < m.pendingKeys.length; i++) {
            RechargePoint p = recharges.get(m.pendingKeys[i]);
            // 消えていたものはすぐ時刻が来る扱いにし、タイマーで外す
            m.pendingArrived[i] = p == null ? Long.MIN_VALUE : p.arrivedMs;
        }
    }

    private static SubMeta newMeta() {
        SubMeta m = new SubMeta();
        m.rechargeKeys = new long[0];
        m.rechargeArrived = new long[0];
        m.rechargeSeen = new long[0];
        m.pendingKeys = new long[0];
        m.pendingArrived = new long[0];
        m.tailSum = BigDecimal.ZERO;
        m.ledgerRows = true;
        m.ledgerOldestArrived = Long.MAX_VALUE;
        m.ledgerOldestSeen = Long.MAX_VALUE;
        return m;
    }

    private static long[] with(long[] keys, long k) {
        int i = Arrays.binarySearch(keys, k);
        if (i >= 0) {
            return keys;
        }
        i = -i - 1;
        long[] r = new long[keys.length + 1];
        System.arraycopy(keys, 0, r, 0, i);
        r[i] = k;
        System.arraycopy(keys, i, r, i + 1, keys.length - i);
        return r;
    }

    private static long[] insertAt(long[] a, int i, long v) {
        long[] r = new long[a.length + 1];
        System.arraycopy(a, 0, r, 0, i);
        r[i] = v;
        System.arraycopy(a, i, r, i + 1, a.length - i);
        return r;
    }

    private static long[] removeAt(long[] a, int i) {
        return cut(a, i, i + 1);
    }

    /** a から [from, to) を除いたもの。 */
    private static long[] cut(long[] a, int from, int to) {
        long[] r = new long[a.length - (to - from)];
        System.arraycopy(a, 0, r, 0, from);
        System.arraycopy(a, to, r, from, a.length - to);
        return r;
    }

    private static long[] without(long[] keys, long k) {
        int i = Arrays.binarySearch(keys, k);
        if (i < 0) {
            return keys;
        }
        long[] r = new long[keys.length - 1];
        System.arraycopy(keys, 0, r, 0, i);
        System.arraycopy(keys, i + 1, r, i, keys.length - i - 1);
        return r;
    }

    /**
     * チャージのうち、最も前に処理した時刻。基準のチャージ(畳んだ範囲で最も新しいもの)は長く残すので数えない
     * (基準だけが TTL で消えても、比べる相手が無くなるだけで、誤った finding にはならない)。
     */
    private static long oldestRechargeSeen(SubMeta m) {
        long keepKey = Long.MIN_VALUE;
        for (long k : m.rechargeKeys) {
            if (Math.floorDiv(k, SLOTS) <= m.frozenUntilMs) {
                keepKey = Math.max(keepKey, k);
            }
        }
        long oldest = Long.MAX_VALUE;
        for (int i = 0; i < m.rechargeKeys.length; i++) {
            if (m.rechargeKeys[i] != keepKey) {
                oldest = Math.min(oldest, m.rechargeSeen[i]);
            }
        }
        return oldest;
    }

    /** 台帳の課金の行(TTL で切れたものは含まない)。 */
    private List<LedgerRow> rows() throws Exception {
        List<LedgerRow> out = new ArrayList<>();
        Iterable<LedgerRow> got = ledger.get();
        if (got != null) {
            for (LedgerRow r : got) {
                out.add(r);
            }
        }
        return out;
    }

    /** 前の版の台帳(開始時刻ごとの項目)を、並びに移し替える。中身(開始時刻ごとの合計)は同じ。 */
    private void migrateLedger(SubMeta m) throws Exception {
        List<LedgerRow> moved = new ArrayList<>();
        for (Map.Entry<Long, LedgerEntry> e : oldLedger.entries()) {
            LedgerEntry v = e.getValue();
            moved.add(LedgerRow.of(e.getKey(), v.sum, v.arrivedMs, v.seenMs));
        }
        if (!moved.isEmpty()) {
            ledger.addAll(moved);
            oldLedger.clear();
        }
        m.ledgerRows = true;
        m.ledgerOldestArrived = Long.MIN_VALUE; // 次の掃除で数える
        meta.update(m);
    }

    /**
     * チャージのキーの一覧を作り直し、各チャージの区間の合計(between)と、最後のチャージより後の課金の合計を
     * 台帳から数え直す。前の版の状態を読んだときと、台帳を畳んだあとに使う。
     */
    private void rebuildBetween(SubMeta m, long[] keys, List<LedgerRow> rows) throws Exception {
        // TTL で消えていたチャージは一覧から外す
        List<RechargePoint> points = new ArrayList<>();
        long[] found = new long[keys.length];
        int n = 0;
        for (long k : keys) {
            RechargePoint p = recharges.get(k);
            if (p != null) {
                points.add(p);
                found[n++] = k;
            }
        }
        long[] sorted = Arrays.copyOf(found, n);
        BigDecimal[] sums = new BigDecimal[sorted.length];
        Arrays.fill(sums, BigDecimal.ZERO);
        BigDecimal tail = BigDecimal.ZERO;
        long tailMax = Long.MIN_VALUE;
        for (LedgerRow e : rows) {
            // 課金の時刻 t が入るのは、t 以上で最も早いチャージの区間(同じ時刻の先頭)
            int i = Arrays.binarySearch(sorted, e.startMs * SLOTS);
            i = i >= 0 ? i : -i - 1;
            if (i < sorted.length) {
                sums[i] = sums[i].add(e.amount);
            } else {
                tail = tail.add(e.amount);
                tailMax = Math.max(tailMax, e.startMs);
            }
        }
        long[] arrived = new long[sorted.length];
        long[] seen = new long[sorted.length];
        for (int i = 0; i < sorted.length; i++) {
            RechargePoint p = points.get(i);
            p.between = sums[i];
            recharges.put(sorted[i], p);
            arrived[i] = p.arrivedMs;
            seen[i] = p.seenMs;
        }
        m.rechargeKeys = sorted;
        m.rechargeArrived = arrived;
        m.rechargeSeen = seen;
        m.tailSum = tail;
        m.tailMaxMs = tailMax;
        m.betweenStale = false;
    }

    // --- 掃除 ---

    /**
     * 古い状態を消す。記録が届いたときにだけ行う(タイマーは使わない)。
     *
     * <p>「古い」は、届いた時刻がウォーターマーク − 窓 より前のもの。ウォーターマークは、読んでいる
     * 全パーティションが「届いた時刻」でそこまで進んだことを表すので、まとめ読みの途中で進みすぎることがない。
     * ウォーターマークがまだ無いとき(入力に時刻が付いていないとき)は何も消さない。
     */
    private void prune(SubMeta m, long watermark) throws Exception {
        if (watermark == Long.MIN_VALUE || watermark >= Long.MAX_VALUE - 1) {
            meta.update(m);
            return;
        }
        if (m.lastPruneMs == Long.MIN_VALUE) {
            m.lastPruneMs = watermark;
            meta.update(m);
            return;
        }
        if (watermark - m.lastPruneMs < windowMs / 8) {
            meta.update(m);
            return;
        }
        long old = watermark - windowMs;
        long oldest = Long.MAX_VALUE;

        // チャージの dedup の ID と重複の fingerprint は、ここでは捨てない。項目ごとの実時間の TTL(window の2倍)で切れ、
        // 読むときには見えなくなり、RocksDB の整理で消える(加入者の項目を iterator で総なめしない)。
        // finding を出している利用(flagged)は window では捨てない(解消・訂正に要る。解消したら捨てる)。

        // 残高の ledger。畳んでよいのは、記録の時刻の順で見て「古いものだけが並んでいる」先頭の部分。
        // 最近届いた記録(チャージでも課金でも)より後の時刻のものは、まだ判定が変わりうるので残す。
        // チャージは管理情報の一覧(キーと届いた時刻)から決め、1件ずつは読まない。ledger は並びを1回読む。
        long[] keys = m.rechargeKeys;
        boolean oldRecharge = false;
        for (long a : m.rechargeArrived) {
            oldRecharge |= a < old;
        }
        if (!oldRecharge && m.ledgerOldestArrived != Long.MIN_VALUE && m.ledgerOldestArrived >= old) {
            // window より前に届いたものが無い: 畳めるものは無い(畳むのは、window より前に届いた行とチャージだけ)。
            // ledger を読まずに、TTL の判定に使う時刻だけを更新する。
            m.oldestSeenMs = Math.min(oldestRechargeSeen(m), m.ledgerOldestSeen);
            m.lastPruneMs = watermark;
            meta.update(m);
            return;
        }
        long horizon = Long.MAX_VALUE;
        long maxMs = Long.MIN_VALUE;
        for (int i = 0; i < keys.length; i++) {
            long ts = Math.floorDiv(keys[i], SLOTS);
            maxMs = Math.max(maxMs, ts);
            if (m.rechargeArrived[i] >= old) {
                horizon = Math.min(horizon, ts - 1);
            }
        }
        List<LedgerRow> rows = rows();
        for (LedgerRow e : rows) {
            maxMs = Math.max(maxMs, e.startMs);
            if (e.arrivedMs >= old) {
                horizon = Math.min(horizon, e.startMs - 1);
            }
        }
        if (horizon == Long.MAX_VALUE) {
            horizon = maxMs;
        }
        if (horizon > m.frozenUntilMs) {
            // horizon 以前で最も新しいチャージを基準に残し、それより前は捨てる。
            // 基準より後で horizon 以前の課金は、基準の carry に畳む。
            Long base = null;
            for (long k : keys) {
                if (Math.floorDiv(k, SLOTS) <= horizon && (base == null || k > base)) {
                    base = k;
                }
            }
            RechargePoint basePoint = base == null ? null : recharges.get(base);
            if (base != null) {
                for (long k : keys) {
                    if (k <= base) {
                        // 畳む範囲のチャージで finding を出したままのものは、遅れて届く課金で直せるように写しを残す
                        RechargePoint q = k == base ? basePoint : recharges.get(k);
                        if (q != null && q.reportedDelta != null) {
                            openBreaks.put(k, q);
                            m.foldedBreaks = true;
                        }
                    }
                    if (k < base) {
                        recharges.remove(k);
                        dropKey(m, k);
                        removePending(m, k);
                    }
                }
            }
            List<LedgerRow> keep = new ArrayList<>();
            for (LedgerRow e : rows) {
                if (e.startMs <= horizon) {
                    if (basePoint != null && e.startMs > Math.floorDiv(base, SLOTS)) {
                        basePoint.carry = basePoint.carry.add(e.amount);
                    }
                } else {
                    keep.add(e);
                }
            }
            boolean folded = keep.size() != rows.size() || m.rechargeKeys.length != keys.length;
            if (keep.size() != rows.size()) {
                ledger.update(keep);
                rows = keep;
            }
            if (basePoint != null) {
                recharges.put(base, basePoint);
            }
            m.frozenUntilMs = horizon;
            if (folded) {
                rebuildBetween(m, m.rechargeKeys, rows);
            }
        }
        // ledger とチャージのうち、最も前に処理したもの。基準のチャージ(畳んだ範囲で最も新しいもの)は長く残すので数えない
        // (基準だけが TTL で消えても、比べる相手が無くなるだけで、誤った finding にはならない)。
        oldest = oldestRechargeSeen(m);
        long rowsArrived = Long.MAX_VALUE;
        long rowsSeen = Long.MAX_VALUE;
        for (LedgerRow e : rows) {
            rowsArrived = Math.min(rowsArrived, e.arrivedMs);
            rowsSeen = Math.min(rowsSeen, e.seenMs);
        }
        m.ledgerOldestArrived = rowsArrived;
        m.ledgerOldestSeen = rowsSeen;
        oldest = Math.min(oldest, rowsSeen);
        m.oldestSeenMs = oldest;
        m.lastPruneMs = watermark;
        meta.update(m);
    }
}
