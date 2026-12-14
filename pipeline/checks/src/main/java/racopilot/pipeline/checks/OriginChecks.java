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

    private void onSequence(FileEvent e, long now, Collector<FindingUpdate> out) throws Exception {
        long seq = e.fileSeq;
        Long last = lastSeq.value();
        Gap low = lowest.value();
        if (last == null) {
            lastSeq.update(seq);
            lowest.update(marker(e, seq));
            return;
        }
        if (seq > last) {
            if (seq > last + 1) {
                openGap(last + 1, seq - 1, e, now, out);
            }
            lastSeq.update(seq);
            return;
        }
        if (low != null && seq < low.to) {
            // これまでで最も小さい番号より前。間が空いていれば、それも抜け(明らかにしたのは、前の「最も小さい」ファイル)。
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
        // 既に通り過ぎた番号。抜けていたファイルが遅れて届いたのかを見る。
        // 抜けは「届いていない番号の続き」1つにつき finding 1件で、対象はその続きのすぐ後ろのファイル。
        // こうしておくと、ファイルがどの順で届いても、最後に残る finding は同じになる。
        for (Gap g : gaps.values()) {
            if (seq >= g.from && seq <= g.to) {
                long from = g.from;
                gaps.remove(from);
                Finding f;
                if (seq < g.to) {
                    // 後ろ側は同じ finding のまま、範囲を縮める
                    g.from = seq + 1;
                    gaps.put(g.from, g);
                    f = gapFinding(g, now);
                    f.detail.put("late_file", String.valueOf(e.sourceFile));
                    out.collect(Findings.revised(f, null));
                } else {
                    g.from = seq + 1; // 残りは無い
                    f = gapFinding(g, now);
                    f.detail.put("late_file", String.valueOf(e.sourceFile));
                    out.collect(Findings.resolved(f, null));
                }
                if (from <= seq - 1) {
                    // 前側は、いま届いたファイルが明らかにした抜けになる
                    openGap(from, seq - 1, e, now, out);
                }
                return;
            }
        }
    }

    private void openGap(long from, long to, FileEvent e, long now, Collector<FindingUpdate> out) throws Exception {
        Gap g = marker(e, to);
        g.from = from;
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
        f.detail.put("missing_count", Long.toString(g.to - g.from + 1));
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
