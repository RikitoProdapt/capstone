package racopilot.pipeline.checks;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.math.BigDecimal;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import org.apache.flink.api.common.functions.OpenContext;
import org.apache.flink.api.common.state.StateTtlConfig;
import org.apache.flink.api.common.state.ValueState;
import org.apache.flink.api.common.state.ValueStateDescriptor;
import org.apache.flink.streaming.api.functions.KeyedProcessFunction;
import org.apache.flink.util.Collector;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.common.Hashing;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;

/**
 * finding をアラームに足し込む。キーは alarm_id(control + dims + 1時間の区切り のハッシュ)。
 * finding が1件届くたびに、足し込んだ結果を ra.alarm に出す(同じ alarm_id の後の値が前の値を置き換える)。
 *
 * <p>訂正(countDelta 0)は前の金額を引いて新しい金額を足す。解消(countDelta -1)は件数と金額を引く。
 * 件数が 0 になったアラームは status を cleared にする。
 */
public class AlarmAggregator extends KeyedProcessFunction<String, FindingUpdate, OutRecord> {
    private static final long serialVersionUID = 1L;
    private static final int HLL_BITS = 10;
    private static final int MAX_SAMPLES = 5;

    /** アラーム1件の足し込みの状態。 */
    public static class AlarmState {
        public String control;
        public Map<String, String> dims = new HashMap<>();
        public long bucketStartMs;
        public long count;
        public BigDecimal amountOver = BigDecimal.ZERO;
        public BigDecimal amountUnder = BigDecimal.ZERO;
        public long firstEventMs = Long.MAX_VALUE;
        public long lastEventMs = Long.MIN_VALUE;
        public long firstDetectedMs;
        public long updatedMs;
        public List<String> sampleRefs = new ArrayList<>();
        /** 加入者の概数を出すための HyperLogLog のレジスタ。 */
        public byte[] hll = new byte[1 << HLL_BITS];

        public AlarmState() {}
    }

    private final long ttlDays;
    private transient ValueState<AlarmState> state;
    private transient org.apache.flink.metrics.Counter lateAfterExpiry;

    public AlarmAggregator(ChecksSettings settings) {
        this.ttlDays = settings.alarmTtlDays;
    }

    @Override
    public void open(OpenContext openContext) {
        ValueStateDescriptor<AlarmState> d = new ValueStateDescriptor<>("alarm", AlarmState.class);
        // 時間帯が過ぎたアラームには次の finding が来ないので、実時間の TTL で消す。
        d.enableTimeToLive(StateTtlConfig.newBuilder(Duration.ofDays(ttlDays)).build());
        state = getRuntimeContext().getState(d);
        lateAfterExpiry = getRuntimeContext().getMetricGroup().counter("alarmUpdateAfterExpiryDropped");
    }

    @Override
    public void processElement(FindingUpdate u, Context ctx, Collector<OutRecord> out) throws Exception {
        Finding f = u.finding;
        AlarmState a = state.value();
        if (a == null && u.countDelta <= 0) {
            // 訂正か解消なのに、足し込み先が無い。状態が TTL で消えたあとに遅れて届いたもの。
            // ここで 0 から作り直すと、下流にある本来のアラームを小さい件数で上書きしてしまうので、出さずに数える。
            lateAfterExpiry.inc();
            return;
        }
        if (a == null) {
            a = new AlarmState();
            a.control = f.control;
            a.dims.putAll(Findings.alarmDims(f));
            a.bucketStartMs = Findings.bucketStart(f.eventMs);
            a.firstDetectedMs = f.detectedMs;
        }
        apply(a, u);
        state.update(a);
        out.collect(new OutRecord(Topics.RA_ALARM, ctx.getCurrentKey(), toJson(ctx.getCurrentKey(), a)));
    }

    static void apply(AlarmState a, FindingUpdate u) {
        Finding f = u.finding;
        if (u.prevDelta != null) {
            addAmount(a, u.prevDelta.negate(), true);
        }
        if (u.countDelta >= 0 && f.delta != null) {
            addAmount(a, f.delta, false);
        }
        a.count = Math.max(0, a.count + u.countDelta);
        if (u.countDelta > 0) {
            if (f.subToken != null) {
                hllAdd(a.hll, f.subToken);
            }
            if (a.sampleRefs.size() < MAX_SAMPLES && !a.sampleRefs.contains(f.refId)) {
                a.sampleRefs.add(f.refId);
            }
        } else if (u.countDelta < 0) {
            a.sampleRefs.remove(f.refId);
        }
        a.firstEventMs = Math.min(a.firstEventMs, f.eventMs);
        // 最初に検知した時刻は、届いた順ではなく、足し込んだ finding の検知した時刻のいちばん早いもの
        a.firstDetectedMs = Math.min(a.firstDetectedMs, f.detectedMs);
        a.lastEventMs = Math.max(a.lastEventMs, f.eventMs);
        a.updatedMs = Math.max(a.updatedMs, f.detectedMs);
    }

    /** 正は取りすぎ、負は取り漏れ。undo のときは、前に足した分を取り消す。 */
    private static void addAmount(AlarmState a, BigDecimal delta, boolean undo) {
        if (undo) {
            // delta は「前の金額の符号を反転したもの」。前が正なら over から、負なら under から引く。
            if (delta.signum() < 0) {
                a.amountOver = a.amountOver.add(delta).max(BigDecimal.ZERO);
            } else {
                a.amountUnder = a.amountUnder.subtract(delta).max(BigDecimal.ZERO);
            }
        } else if (delta.signum() > 0) {
            a.amountOver = a.amountOver.add(delta);
        } else {
            a.amountUnder = a.amountUnder.add(delta.negate());
        }
    }

    static String toJson(String alarmId, AlarmState a) {
        ObjectNode n = Json.object();
        n.put("alarm_id", alarmId);
        n.put("control", a.control);
        ObjectNode d = n.putObject("dims");
        for (Map.Entry<String, String> e : new TreeMap<>(a.dims).entrySet()) {
            d.put(e.getKey(), e.getValue());
        }
        n.put("bucket_start", Json.iso(a.bucketStartMs));
        n.put("count", a.count);
        n.put("amount_over", Findings.money(a.amountOver));
        n.put("amount_under", Findings.money(a.amountUnder));
        n.put("subscribers", hllEstimate(a.hll));
        n.put("first_event_time", Json.iso(a.firstEventMs));
        n.put("last_event_time", Json.iso(a.lastEventMs));
        n.put("first_detected_at", Json.iso(a.firstDetectedMs));
        n.put("updated_at", Json.iso(a.updatedMs));
        n.put("status", a.count > 0 ? "open" : "cleared");
        Findings.array(n, "sample_refs", a.sampleRefs);
        return Json.write(n);
    }

    // --- 加入者の概数(HyperLogLog、レジスタ 1024 個、誤差の目安 3% 前後) ---

    static void hllAdd(byte[] reg, String value) {
        byte[] h = Hashing.sha256(value);
        long x = 0;
        for (int i = 0; i < 8; i++) {
            x = (x << 8) | (h[i] & 0xFF);
        }
        int idx = (int) (x >>> (64 - HLL_BITS));
        long rest = x << HLL_BITS;
        int rank = Math.min(Long.numberOfLeadingZeros(rest) + 1, 64 - HLL_BITS + 1);
        if (rank > reg[idx]) {
            reg[idx] = (byte) rank;
        }
    }

    static long hllEstimate(byte[] reg) {
        int m = reg.length;
        double sum = 0;
        int zeros = 0;
        for (byte b : reg) {
            sum += Math.pow(2, -b);
            if (b == 0) {
                zeros++;
            }
        }
        double alpha = 0.7213 / (1 + 1.079 / m);
        double e = alpha * m * m / sum;
        if (e <= 2.5 * m && zeros > 0) {
            e = m * Math.log((double) m / zeros); // 少ないときは線形に数える
        }
        return Math.round(e);
    }
}
