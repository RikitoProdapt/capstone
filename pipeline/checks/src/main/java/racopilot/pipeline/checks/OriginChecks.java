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
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;
import racopilot.pipeline.checks.Model.FileEvent;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.common.Clock;

/**
 * ファイルの検査。キーは「流れ + 装置(または相手)」。
 *
 * <ul>
 * <li>FILE_SEQUENCE_GAP: HEADER が届いたとき、同じ装置・同じ流れの連番が飛んでいれば出す。
 *     抜けていたファイルが後から届いたら、finding を訂正し、全部そろえば解消する(アラームは cleared になる)。
 *     finding は「届いていない番号の続き」ごとに1件で、届く順が違っても最後に残るものは同じ。
 * <li>FILE_COUNT_MISMATCH: TRAILER が届いたとき、宣言した件数と届いた件数が違えば出す。
 * </ul>
 *
 * 同じファイルの HEADER / TRAILER がもう一度届いた場合は再送として捨てる。
 * ファイルの時刻は ra.file に arrived_at しか無いので、それを出来事の時刻に使う。
 */
public class OriginChecks extends KeyedProcessFunction<String, FileEvent, FindingUpdate> {
    private static final long serialVersionUID = 1L;

    /** まだ埋まっていない連番の抜け。from〜to が届いていない。 */
    public static class Gap {
        public long from;
        public long to;
        /** 連番の最大値をまたぐ抜け(from > to)のとき、その最大値。またがなければ 0。 */
        public long maxSeq;
        /** 抜けを明らかにしたファイル(finding の対象)。 */
        public String sourceFile;
        public long eventMs;
        public String neToken;
        public String partnerId;
        public String stream;

        public Gap() {}
    }

    /** 見たファイル。 */
    public static class FileSeen {
        public boolean header;
        public boolean trailer;
        public long arrivedMs;

        public FileSeen() {}
    }

    /** キーごとの時刻の管理。 */
    public static class Meta {
        public long maxEventMs = Long.MIN_VALUE;
        public long lastPruneMs = Long.MIN_VALUE;

        public Meta() {}
    }

    private final long retentionMs;
    private final Clock clock;
    private transient ValueState<Long> lastSeq;
    /** これまでに届いた最も小さい連番のファイル(to に番号)。 */
    private transient ValueState<Gap> lowest;
    private transient MapState<Long, Gap> gaps;
    private transient MapState<String, FileSeen> files;
    private transient ValueState<Meta> meta;
    private transient org.apache.flink.metrics.Counter sequenceResets;
    private transient org.apache.flink.metrics.Counter staleFiles;

    public OriginChecks(ChecksSettings settings, Clock clock) {
        this.retentionMs = settings.retentionMs();
        this.clock = clock;
    }

    @Override
    public void open(OpenContext openContext) {
        lastSeq = getRuntimeContext().getState(new ValueStateDescriptor<>("last-seq", Types.LONG));
        lowest = getRuntimeContext().getState(new ValueStateDescriptor<>("lowest-seq", Gap.class));
        gaps = getRuntimeContext().getMapState(new MapStateDescriptor<>("gaps", Types.LONG, TypeInformation.of(Gap.class)));
        files = getRuntimeContext().getMapState(
                new MapStateDescriptor<>("files", Types.STRING, TypeInformation.of(FileSeen.class)));
        meta = getRuntimeContext().getState(new ValueStateDescriptor<>("meta", Meta.class));
        sequenceResets = getRuntimeContext().getMetricGroup().counter("sequenceResets");
        staleFiles = getRuntimeContext().getMetricGroup().counter("filesFromBeforeWrap");
    }

    @Override
    public void processElement(FileEvent e, Context ctx, Collector<FindingUpdate> out) throws Exception {
        long now = clock.nowMs();
        String fileKey = e.sourceFile == null ? "?" : e.sourceFile;
        FileSeen seenFile = files.get(fileKey);
        if (seenFile == null) {
            seenFile = new FileSeen();
        }
        seenFile.arrivedMs = Math.max(seenFile.arrivedMs, e.arrivedMs);
        if ("HEADER".equals(e.kind)) {
            if (!seenFile.header || e.sourceFile == null) {
                seenFile.header = true;
                if (e.fileSeq != null) {
                    onSequence(e, now, out);
                }
            }
        } else if ("TRAILER".equals(e.kind)) {
            if (!seenFile.trailer || e.sourceFile == null) {
                seenFile.trailer = true;
                onTrailer(e, now, out);
            }
        }
        files.put(fileKey, seenFile);
        prune(e.arrivedMs);
    }

    private static final java.util.regex.Pattern SEQ_IN_NAME =
            java.util.regex.Pattern.compile("_(\\d{1,17})\\.[A-Za-z0-9]+$");

    /**
     * 連番の最大値。ファイル名の末尾の連番の桁数から決める(6桁なら 999999。その次は 1 に戻る)。
     * 名前から分からなければ 0(一巡を考えない)。
     */
    static long maxSeqOf(String sourceFile) {
        if (sourceFile == null) {
            return 0;
        }
        java.util.regex.Matcher m = SEQ_IN_NAME.matcher(sourceFile);
        return m.find() ? (long) Math.pow(10, m.group(1).length()) - 1 : 0;
    }

    private static boolean contains(Gap g, long seq) {
        return g.from <= g.to ? seq >= g.from && seq <= g.to : seq >= g.from || seq <= g.to;
    }

    static long size(Gap g) {
        return g.from <= g.to ? g.to - g.from + 1 : (g.maxSeq - g.from + 1) + g.to;
    }

    private void onSequence(FileEvent e, long now, Collector<FindingUpdate> out) throws Exception {
        long seq = e.fileSeq;
        Long last = lastSeq.value();
        Gap low = lowest.value();
        if (last == null) {
            lastSeq.update(seq);
            lowest.update(marker(e, seq));
            return;
        }
        // 1. 抜けていたファイルが遅れて届いた。
        //    抜けは「届いていない番号の続き」1つにつき finding 1件で、対象はその続きのすぐ後ろのファイル。
        //    こうしておくと、ファイルがどの順で届いても、最後に残る finding は同じになる。
        for (Gap g : gaps.values()) {
            if (contains(g, seq)) {
                fill(g, seq, e, now, out);
                return;
            }
        }
        long max = maxSeqOf(e.sourceFile);
        long half = (max + 1) / 2;
        if (seq > last) {
            if (max > 0 && seq - last >= half) {
                // 一巡する前の番号が遅れて届いた(前に進んだのではない)。抜けは既に追っていないので数えるだけ。
                staleFiles.inc();
                return;
            }
            if (seq > last + 1) {
                openGap(last + 1, seq - 1, 0, e, now, out);
            }
            lastSeq.update(seq);
            return;
        }
        // ここから先は seq <= last。
        // 2. 連番が最大値を越えて 1 に戻った(一巡)。最大値をはさんだ前向きの距離が半周より短ければ一巡と見る。
        if (max > 0) {
            long forward = seq - last + max;
            if (forward < half) {
                if (forward > 1) {
                    long from = last == max ? 1 : last + 1;
                    long to = seq == 1 ? max : seq - 1;
                    openGap(from, to, max, e, now, out);
                }
                lastSeq.update(seq);
                lowest.update(marker(e, seq));
                return;
            }
        }
        if (low != null && seq < low.to) {
            // 3. これまでで最も小さい番号より前。間が空いていれば、それも抜け(明らかにしたのは、前の「最も小さい」ファイル)。
            if (seq + 1 <= low.to - 1) {
                Gap g = new Gap();
                g.from = seq + 1;
                g.to = low.to - 1;
                g.sourceFile = low.sourceFile;
                g.eventMs = low.eventMs;
                g.neToken = low.neToken;
                g.partnerId = low.partnerId;
                g.stream = low.stream;
                gaps.put(g.from, g);
                out.collect(Findings.opened(gapFinding(g, now)));
            }
            lowest.update(marker(e, seq));
            return;
        }
        // 4. 既に届いた範囲の番号が、別のファイルでもう一度使われた。装置の連番が振り直された(リセット)。
        //    新しい並びとして追い直す。前の並びの抜けは番号がすぐに使い回されるので、追うのをやめる(finding は残る)。
        List<Long> old = new ArrayList<>();
        for (Long k : gaps.keys()) {
            old.add(k);
        }
        for (Long k : old) {
            gaps.remove(k);
        }
        lastSeq.update(seq);
        lowest.update(marker(e, seq));
        sequenceResets.inc();
    }

    /** 抜け g の中の番号 seq が届いた。後ろ側は同じ finding のまま範囲を縮め、前側は届いたファイルが明らかにした抜けにする。 */
    private void fill(Gap g, long seq, FileEvent e, long now, Collector<FindingUpdate> out) throws Exception {
        long from = g.from;
        gaps.remove(from);
        long next = g.maxSeq > 0 && seq == g.maxSeq ? 1 : seq + 1;
        long prev = g.maxSeq > 0 && seq == 1 ? g.maxSeq : seq - 1;
        boolean afterEmpty = seq == g.to;
        boolean beforeEmpty = seq == from;
        g.from = next;
        if (afterEmpty) {
            g.from = from; // 解消の記録には、最後に残っていた範囲を載せる
            g.to = seq;
            Finding f = gapFinding(g, now);
            f.detail.put("late_file", String.valueOf(e.sourceFile));
            out.collect(Findings.resolved(f, null));
        } else {
            gaps.put(g.from, g);
            Finding f = gapFinding(g, now);
            f.detail.put("late_file", String.valueOf(e.sourceFile));
            out.collect(Findings.revised(f, null));
        }
        if (!beforeEmpty) {
            openGap(from, prev, g.maxSeq, e, now, out);
        }
    }

    private void openGap(long from, long to, long maxSeq, FileEvent e, long now, Collector<FindingUpdate> out)
            throws Exception {
        Gap g = marker(e, to);
        g.from = from;
        g.maxSeq = from > to ? maxSeq : 0;
        gaps.put(g.from, g);
        out.collect(Findings.opened(gapFinding(g, now)));
    }

    /** ファイル e の情報を持つ Gap。to に番号を入れる。 */
    private static Gap marker(FileEvent e, long to) {
        Gap g = new Gap();
        g.to = to;
        g.sourceFile = e.sourceFile;
        g.eventMs = e.arrivedMs;
        g.neToken = e.neToken;
        g.partnerId = e.partnerId;
        g.stream = e.stream;
        return g;
    }

    private static Finding gapFinding(Gap g, long now) {
        Finding f = Findings.create(Findings.FILE_SEQUENCE_GAP, "file", g.sourceFile, g.eventMs, now);
        f.neToken = g.neToken;
        f.partnerId = g.partnerId;
        f.sourceFile = g.sourceFile;
        f.stream = g.stream;
        f.expected = BigDecimal.valueOf(g.from);
        f.actual = BigDecimal.valueOf(g.to + 1);
        f.detail.put("stream", String.valueOf(g.stream));
        f.detail.put("missing_from", Long.toString(g.from));
        f.detail.put("missing_to", Long.toString(g.to));
        f.detail.put("missing_count", Long.toString(size(g)));
        if (g.from > g.to) {
            f.detail.put("wraps_at", Long.toString(g.maxSeq));
        }
        return f;
    }

    private void onTrailer(FileEvent e, long now, Collector<FindingUpdate> out) {
        if (e.declaredCount == null || e.arrivedCount == null || e.declaredCount.equals(e.arrivedCount)) {
            return;
        }
        String ref = e.sourceFile != null ? e.sourceFile : e.origin() + "@" + e.arrivedMs;
        Finding f = Findings.create(Findings.FILE_COUNT_MISMATCH, "file", ref, e.arrivedMs, now);
        f.neToken = e.neToken;
        f.partnerId = e.partnerId;
        f.sourceFile = e.sourceFile;
        f.stream = e.stream;
        f.expected = BigDecimal.valueOf(e.declaredCount);
        f.actual = BigDecimal.valueOf(e.arrivedCount);
        f.detail.put("stream", e.stream);
        f.detail.put("missing_count", Long.toString(e.declaredCount - e.arrivedCount));
        if (e.fileSeq != null) {
            f.detail.put("file_seq", Long.toString(e.fileSeq));
        }
        out.collect(Findings.opened(f));
    }

    /** 古いファイルの記録と、埋まらないままの抜けの追跡をやめる。基準はこのキーに届いた時刻。 */
    private void prune(long eventMs) throws Exception {
        Meta m = meta.value();
        if (m == null) {
            m = new Meta();
            m.lastPruneMs = eventMs;
        }
        m.maxEventMs = Math.max(m.maxEventMs, eventMs);
        if (m.maxEventMs - m.lastPruneMs >= retentionMs / 8) {
            long horizon = m.maxEventMs - retentionMs;
            List<String> oldFiles = new ArrayList<>();
            for (Map.Entry<String, FileSeen> f : files.entries()) {
                if (f.getValue().arrivedMs < horizon) {
                    oldFiles.add(f.getKey());
                }
            }
            for (String k : oldFiles) {
                files.remove(k);
            }
            List<Long> oldGaps = new ArrayList<>();
            for (Gap g : gaps.values()) {
                if (g.eventMs < horizon) {
                    oldGaps.add(g.from);
                }
            }
            for (Long k : oldGaps) {
                gaps.remove(k);
            }
            m.lastPruneMs = m.maxEventMs;
        }
        meta.update(m);
    }
}
