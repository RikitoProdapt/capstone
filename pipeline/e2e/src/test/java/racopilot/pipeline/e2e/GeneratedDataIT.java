package racopilot.pipeline.e2e;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.runtime.testutils.MiniClusterResourceConfiguration;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.apache.flink.test.junit5.MiniClusterExtension;
import org.apache.flink.util.CloseableIterator;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.MethodOrderer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestMethodOrder;
import org.apache.flink.api.common.eventtime.WatermarkStrategy;
import org.apache.flink.api.common.typeinfo.TypeInformation;
import org.apache.flink.connector.kafka.source.KafkaSource;
import org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer;
import org.apache.flink.streaming.api.datastream.DataStream;
import racopilot.pipeline.checks.ChecksJob;
import racopilot.pipeline.common.KafkaIo;
import org.junit.jupiter.api.extension.RegisterExtension;
import org.junit.jupiter.api.io.TempDir;
import racopilot.pipeline.checks.ChecksSettings;
import racopilot.pipeline.checks.ChecksTopology;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.EnvFactory;
import racopilot.pipeline.common.Json;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.OutRecord;
import racopilot.pipeline.common.Topics;
import racopilot.pipeline.intake.IntakeSettings;
import racopilot.pipeline.intake.IntakeTopology;
import racopilot.pipeline.masking.Masker;
import racopilot.pipeline.masking.RefTables;

/**
 * simulator が作ったデータ(data/generated、全14日)を、intake と checks に通す。MiniCluster、Kafka なし。
 *
 * <p>メッセージは opsim.emit と同じ決まりで並べる(利用ファイルは created_utc、チャージとログはその時刻、
 * 精算は利用日の翌日 02:00 UTC。キーとヘッダ line_no も同じ)。
 * 確かめること: (a) 退けた行が無いこと、seeded_sensitive.json の平文がどの出力にも無いこと、
 * (b) 正解(ground_truth.json と eval.label)どおりに確定側の control が出ること、ラベルの無い記録に出ていないこと。
 * 正解とラベルを読むのはこのテスト(評価)だけで、checks には渡さない。
 */
@TestMethodOrder(MethodOrderer.MethodName.class)
class GeneratedDataIT {
    @RegisterExtension
    static final MiniClusterExtension FLINK = new MiniClusterExtension(new MiniClusterResourceConfiguration.Builder()
            .setNumberTaskManagers(1).setNumberSlotsPerTaskManager(4).build());

    /** 送る単位。ファイル1つ、またはチャージ・ログの1行。 */
    static final class Batch {
        final long timeMs;
        final List<KafkaMsg> messages = new ArrayList<>();

        Batch(long timeMs) {
            this.timeMs = timeMs;
        }
    }

    static Path repoRoot() {
        Path p = Paths.get("").toAbsolutePath();
        while (p != null && !Files.exists(p.resolve("docs/reference/contracts.md"))) {
            p = p.getParent();
        }
        return p;
    }

    static List<String> lines(Path file) throws IOException {
        List<String> out = new ArrayList<>();
        for (String l : new String(Files.readAllBytes(file), StandardCharsets.UTF_8).split("\n")) {
            String s = l.endsWith("\r") ? l.substring(0, l.length() - 1) : l;
            if (!s.isEmpty()) {
                out.add(s);
            }
        }
        return out;
    }

    static List<KafkaMsg> operatorMessages(Path data) throws IOException {
        List<Batch> batches = new ArrayList<>();
        List<Path> usageFiles;
        try (Stream<Path> walk = Files.walk(data.resolve("usage"))) {
            usageFiles = walk.filter(Files::isRegularFile).sorted().collect(Collectors.toList());
        }
        for (Path f : usageFiles) {
            String name = f.getFileName().toString();
            boolean csv = name.endsWith(".csv");
            List<String> ls = lines(f);
            String created = csv ? ls.get(0).split(",")[4] : ls.get(0).substring(87, 107).trim();
            Batch b = new Batch(Instant.parse(created).toEpochMilli());
            long n = 0;
            for (String l : ls) {
                b.messages.add(new KafkaMsg(csv ? Topics.OP_USAGE_CSV : Topics.OP_USAGE_FW, name, l, ++n));
            }
            batches.add(b);
        }
        long n = 0;
        for (String l : lines(data.resolve("recharges.jsonl"))) {
            JsonNode r = Json.parseOrNull(l);
            Batch b = new Batch(Instant.parse(r.get("timestamp").asText()).toEpochMilli());
            b.messages.add(new KafkaMsg(Topics.OP_RECHARGE, r.get("msisdn").asText(), l, ++n));
            batches.add(b);
        }
        n = 0;
        for (String l : lines(data.resolve("logs.txt"))) {
            Batch b = new Batch(Instant.parse(l.substring(0, l.indexOf(' '))).toEpochMilli());
            String host = l.substring(l.indexOf("host=") + 5, l.indexOf(' ', l.indexOf("host=")));
            b.messages.add(new KafkaMsg(Topics.OP_LOG, host, l, ++n));
            batches.add(b);
        }
        try (Stream<Path> walk = Files.list(data.resolve("settlement"))) {
            for (Path f : walk.sorted().collect(Collectors.toList())) {
                List<String> ls = lines(f);
                String[] h = ls.get(0).split(",");
                Batch b = new Batch(LocalDate.parse(h[3]).plusDays(1).atTime(2, 0).toInstant(ZoneOffset.UTC).toEpochMilli());
                long k = 0;
                for (String l : ls) {
                    b.messages.add(new KafkaMsg(Topics.OP_SETTLEMENT, h[2], l, ++k));
                }
                batches.add(b);
            }
        }
        batches.sort(Comparator.comparingLong(b -> b.timeMs));
        List<KafkaMsg> out = new ArrayList<>();
        long offset = 0;
        for (Batch b : batches) {
            for (KafkaMsg m : b.messages) {
                out.add(m.at(0, offset++));
            }
        }
        return out;
    }

    static List<OutRecord> collect(org.apache.flink.streaming.api.datastream.DataStream<OutRecord> s) throws Exception {
        List<OutRecord> out = new ArrayList<>();
        try (CloseableIterator<OutRecord> it = s.executeAndCollect()) {
            it.forEachRemaining(out::add);
        }
        return out;
    }

    static StreamExecutionEnvironment env(racopilot.pipeline.common.JobSettings s, Path dir, String name) {
        s.checkpointDir = dir.resolve(name).toString();
        s.stateBackend = "rocksdb";
        s.parallelism = 2;
        Configuration conf = EnvFactory.configuration(s, name);
        conf.setString("restart-strategy.type", "none");
        StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment(conf);
        env.setParallelism(2);
        return env;
    }

    static final String TEST_KEY = "test-key-not-for-production";
    /** intake の出力(マスク済み)。テストの間で使い回す。 */
    static List<OutRecord> maskedCache;

    /** データセットの場所。既定はリポジトリの data/generated。RA_GENERATED_DIR で変えられる(関門は縮小版を別の場所に作る)。 */
    static Path dataDir() {
        String override = System.getenv("RA_GENERATED_DIR");
        Path root = repoRoot();
        Path gen = override != null ? Paths.get(override) : (root == null ? null : root.resolve("data/generated"));
        boolean present = gen != null && Files.isDirectory(gen.resolve("usage"));
        // 関門(CI=1)では飛ばさずに落とす。データが無いまま「通った」にしない(ci/gates.py が先にデータを作る)
        if (System.getenv("CI") != null && !present) {
            throw new AssertionError("データセットが無い: " + gen + "(関門では e2e を飛ばさない)");
        }
        Assumptions.assumeTrue(present,
                "data/generated が無いので飛ばす。先に simulator で `uv run python -m opsim.generate --seed 7 --out data/generated` を実行すること");
        return gen;
    }

    static synchronized List<OutRecord> masked(Path dir) throws Exception {
        if (maskedCache == null) {
            Path data = dataDir();
            IntakeSettings is = new IntakeSettings();
            Files.writeString(dir.resolve("mask.key"), TEST_KEY + "\n");
            is.maskKeyFile = dir.resolve("mask.key").toString();
            is.refDir = data.getParent().resolve("landing/ref").toString();
            List<KafkaMsg> op = operatorMessages(data);
            maskedCache = collect(IntakeTopology.build(env(is, dir, "gen-intake").fromData(op), is, Clock.SYSTEM));
            System.out.println("GeneratedDataIT 入力 " + op.size() + " 件");
        }
        return maskedCache;
    }

    static List<KafkaMsg> tariffMessages(Path data) throws IOException {
        List<KafkaMsg> out = new ArrayList<>();
        long offset = 0;
        for (JsonNode t : Json.MAPPER.readTree(data.resolve("tariffs.json").toFile())) {
            // 文書どおりの料金表を ra.tariff の形で渡す(項目は同じ。docintake が PDF から作るものの代わり)
            out.add(new KafkaMsg(Topics.RA_TARIFF, t.get("tariff_id").asText(), Json.write(t), null).at(0, offset++));
        }
        return out;
    }

    static Map<String, String> labels(List<OutRecord> records) {
        Map<String, String> labels = new HashMap<>();
        for (OutRecord r : records) {
            if (r.topic.equals(Topics.EVAL_LABEL)) {
                JsonNode n = Json.parseOrNull(r.value);
                labels.put(n.get("record_id").asText(), n.get("gt_incident_id").asText());
            }
        }
        return labels;
    }

    /** checks の出力の最後の状態(同じ ID は後の値が勝つ)と、control ごとの件数。 */
    static final class Outcome {
        final List<JsonNode> open = new ArrayList<>();
        /** control → [開いている finding, うちラベルあり, ラベルなし] */
        final Map<String, long[]> perControl = new TreeMap<>();
        final Map<String, Long> openAlarmCounts = new TreeMap<>();
        final Map<String, List<JsonNode>> openAlarms = new TreeMap<>();
        String report;

        long count(String control) {
            return perControl.getOrDefault(control, new long[3])[0];
        }

        List<JsonNode> of(String control) {
            return open.stream().filter(f -> f.get("control").asText().equals(control)).collect(Collectors.toList());
        }
    }

    static Outcome outcome(String title, List<OutRecord> results, Map<String, String> labels) throws IOException {
        Map<String, JsonNode> findings = new LinkedHashMap<>();
        Map<String, JsonNode> alarms = new LinkedHashMap<>();
        for (OutRecord r : results) {
            JsonNode n = Json.parseOrNull(r.value);
            if (r.topic.equals(Topics.RA_FINDING)) {
                findings.put(n.get("finding_id").asText(), n);
            } else {
                alarms.put(n.get("alarm_id").asText(), n);
            }
        }
        Outcome o = new Outcome();
        Map<String, Long> resolved = new TreeMap<>();
        Map<String, Map<String, Long>> byIncident = new TreeMap<>();
        for (JsonNode f : findings.values()) {
            String control = f.get("control").asText();
            if (f.get("detail").get("status").asText().equals("resolved")) {
                resolved.merge(control, 1L, Long::sum);
                continue;
            }
            o.open.add(f);
            long[] c = o.perControl.computeIfAbsent(control, k -> new long[3]);
            c[0]++;
            // 利用の記録に付く control は、ラベル(eval.label)の有無で分ける
            if (f.get("ref_type").asText().equals("usage") && !control.equals("PARSE_REJECT")) {
                String label = labels.get(f.get("ref_id").asText());
                c[label != null ? 1 : 2]++;
                byIncident.computeIfAbsent(control, k -> new TreeMap<>()).merge(String.valueOf(label), 1L, Long::sum);
            }
        }
        Map<String, Long> cleared = new TreeMap<>();
        for (JsonNode a : alarms.values()) {
            String control = a.get("control").asText();
            if (a.get("status").asText().equals("open")) {
                o.openAlarmCounts.merge(control, a.get("count").asLong(), Long::sum);
                o.openAlarms.computeIfAbsent(control, k -> new ArrayList<>()).add(a);
            } else {
                cleared.merge(control, 1L, Long::sum);
            }
        }
        StringBuilder report = new StringBuilder(title
                + " control ごとの件数(開いている finding / うち印あり / 印なし / 開いているアラーム)\n");
        o.perControl.forEach((k, c) -> report.append(String.format("  %-22s %6d %6d %6d %6d  %s%n", k, c[0], c[1], c[2],
                o.openAlarms.getOrDefault(k, List.of()).size(), byIncident.getOrDefault(k, Map.of()))));
        report.append("  解消済みの finding ").append(resolved).append("\n  消えたアラーム ").append(cleared).append("\n");
        o.report = report.toString();
        System.out.print(o.report);
        Files.writeString(Paths.get("target/generated-data-report.txt"), o.report,
                java.nio.file.StandardOpenOption.CREATE, java.nio.file.StandardOpenOption.APPEND);
        return o;
    }

    /** 正解(ground_truth.json)と同じ件数であること。ラベルの無い記録・正解に無い場所には出ていないこと。 */
    static void assertMatchesTruth(Outcome o, Map<String, String> labels, Path data, String droppedNeToken) throws IOException {
        JsonNode truth = Json.MAPPER.readTree(data.resolve("ground_truth.json").toFile());
        Map<String, JsonNode> incident = new HashMap<>();
        truth.get("incidents").forEach(i -> incident.put(i.get("gt_incident_id").asText(), i));

        // INC-GT-1: 名指しされたタリフの RATING_MISMATCH
        String badTariff = incident.get("INC-GT-1").get("dims").get("tariff_id").asText();
        List<JsonNode> mismatch = o.of("RATING_MISMATCH");
        assertEquals(incident.get("INC-GT-1").get("expected_controls").get("RATING_MISMATCH").asLong(),
                mismatch.stream().filter(f -> "INC-GT-1".equals(labels.get(f.get("ref_id").asText()))
                        && f.get("dims").get("tariff_id").asText().equals(badTariff)).count());
        double over = mismatch.stream().filter(f -> "INC-GT-1".equals(labels.get(f.get("ref_id").asText())))
                .mapToDouble(f -> f.get("delta").asDouble()).sum();
        assertEquals(incident.get("INC-GT-1").get("expected_over_amount").asDouble(), over, 0.005);

        // INC-GT-3: DUPLICATE_CHARGE
        assertEquals(incident.get("INC-GT-3").get("expected_controls").get("DUPLICATE_CHARGE").asLong(),
                o.of("DUPLICATE_CHARGE").stream()
                        .filter(f -> "INC-GT-3".equals(labels.get(f.get("ref_id").asText()))).count());

        // INC-GT-4: 相手先の UNRATED_USAGE と、精算の不一致
        String partner = incident.get("INC-GT-4").get("dims").get("partner_id").asText();
        assertEquals(incident.get("INC-GT-4").get("expected_controls").get("UNRATED_USAGE").asLong(),
                o.of("UNRATED_USAGE").stream().filter(f -> "INC-GT-4".equals(labels.get(f.get("ref_id").asText()))
                        && partner.equals(f.get("dims").get("partner_id").asText())).count());
        assertEquals(incident.get("INC-GT-4").get("expected_controls").get("SETTLEMENT_MISMATCH").asLong(),
                o.of("SETTLEMENT_MISMATCH").stream()
                        .filter(f -> partner.equals(f.get("dims").get("partner_id").asText())).count());

        // INC-GT-5: C-118 の INVALID_ZERO_RATING。アラームも cell_cluster を持つ。
        assertEquals(incident.get("INC-GT-5").get("expected_controls").get("INVALID_ZERO_RATING").asLong(),
                o.of("INVALID_ZERO_RATING").stream()
                        .filter(f -> "INC-GT-5".equals(labels.get(f.get("ref_id").asText()))
                                && f.get("dims").get("cell_cluster").asText().equals("C-118")).count());
        for (JsonNode a : o.openAlarms.get("INVALID_ZERO_RATING")) {
            assertEquals("C-118", a.get("dims").path("cell_cluster").asText(), "アラームの cell_cluster");
        }

        // INC-GT-2: 落とした装置のファイル系の control
        JsonNode expected2 = incident.get("INC-GT-2").get("expected_controls");
        for (String control : List.of("FILE_COUNT_MISMATCH", "MEDIATION_IN_OUT_DIFF", "FILE_SEQUENCE_GAP")) {
            assertEquals(expected2.get(control).asLong(), o.count(control), control);
            if (droppedNeToken != null) {
                assertEquals(expected2.get(control).asLong(), o.of(control).stream()
                        .filter(f -> droppedNeToken.equals(f.get("dims").get("ne_token").asText())).count(), control);
            }
        }

        o.perControl.forEach((k, c) -> assertEquals(0, c[2], k + " が印の無い記録に出ている"));
        assertEquals(incident.get("INC-GT-4").get("expected_controls").get("SETTLEMENT_MISMATCH").asLong(),
                o.count("SETTLEMENT_MISMATCH"));
        assertEquals(0, o.count("RECHARGE_ARITHMETIC"), "RECHARGE_ARITHMETIC は正解に無い");
        // BALANCE_CONTINUITY: 送り手は壊れた行も課金している。持ち主が読めない行(途中で切れた行、番号が空の行)の分は検査に
        // 届かないので、その加入者の、その行より後の最初のチャージで残高が合わない(前のチャージがあれば)。読める壊れた行は、
        // 検査が台帳に入れるので合う
        assertEquals(new java.util.TreeSet<>(expectedBalanceBreaks(data)), new java.util.TreeSet<>(
                o.of("BALANCE_CONTINUITY").stream().map(f -> f.get("ref_id").asText()).collect(Collectors.toList())),
                "BALANCE_CONTINUITY の対象のチャージ");
        // 送り手が混ぜた壊れた行は、1 行ずつ PARSE_REJECT になる(数は manifest の usage_bad_lines)
        long badLines = Json.MAPPER.readTree(data.resolve("manifest.json").toFile()).get("counts").get("usage_bad_lines").asLong();
        assertEquals(badLines, o.count("PARSE_REJECT"), "PARSE_REJECT は壊れた行の数");
        // 開いているアラームの件数の合計は、開いている finding の数と同じ(消えたものが残っていない)
        o.perControl.forEach((k, c) -> assertEquals(c[0], o.openAlarmCounts.getOrDefault(k, 0L), k + " のアラームの件数"));
        assertEquals(o.perControl.keySet(), o.openAlarmCounts.keySet());
    }

    /** 正解の bad_lines とチャージから、残高が合わなくなるチャージ(recharge_id)を導く。 */
    static List<String> expectedBalanceBreaks(Path data) throws IOException {
        JsonNode truth = Json.MAPPER.readTree(data.resolve("ground_truth.json").toFile());
        Map<String, List<JsonNode>> byNumber = new HashMap<>();
        for (String line : Files.readAllLines(data.resolve("recharges.jsonl"), StandardCharsets.UTF_8)) {
            if (!line.isBlank()) {
                JsonNode r = Json.MAPPER.readTree(line);
                byNumber.computeIfAbsent(r.get("msisdn").asText(), k -> new ArrayList<>()).add(r);
            }
        }
        java.util.Set<String> out = new java.util.TreeSet<>();
        for (JsonNode b : truth.path("bad_lines")) {
            String kind = b.get("kind").asText();
            if (!kind.equals("truncated") && !kind.equals("empty_msisdn") || b.get("rated").asDouble() == 0) {
                continue;
            }
            String start = b.get("start").asText();
            JsonNode next = null;
            boolean before = false;
            for (JsonNode r : byNumber.getOrDefault(b.get("msisdn").asText(), List.of())) {
                String ts = r.get("timestamp").asText();
                if (ts.compareTo(start) < 0) {
                    before = true;
                } else if (next == null || ts.compareTo(next.get("timestamp").asText()) < 0) {
                    next = r;
                }
            }
            if (before && next != null) {
                out.add(next.get("recharge_id").asText());
            }
        }
        return new ArrayList<>(out);
    }

    static String droppedNeToken(Path data) throws IOException {
        JsonNode truth = Json.MAPPER.readTree(data.resolve("ground_truth.json").toFile());
        Masker masker = new Masker(TEST_KEY.getBytes(StandardCharsets.UTF_8), RefTables.empty());
        for (JsonNode i : truth.get("incidents")) {
            if (i.get("gt_incident_id").asText().equals("INC-GT-2")) {
                return masker.host(i.get("dims").get("ne_host").asText());
            }
        }
        throw new IllegalStateException("INC-GT-2 が無い");
    }

    @Test
    void t1_generatedDatasetThroughIntakeAndChecks(@TempDir Path dir) throws Exception {
        Path data = dataDir();
        Files.deleteIfExists(Paths.get("target/generated-data-report.txt"));
        List<OutRecord> masked = masked(dir);

        Map<String, Long> perTopic = masked.stream().collect(Collectors.groupingBy(r -> r.topic, TreeMap::new, Collectors.counting()));
        Map<String, Long> rejectReasons = masked.stream().filter(r -> r.topic.equals(Topics.RA_REJECT))
                .collect(Collectors.groupingBy(r -> Json.parseOrNull(r.value).get("source").asText() + "/"
                        + Json.parseOrNull(r.value).get("reason").asText(), TreeMap::new, Collectors.counting()));
        System.out.println("GeneratedDataIT 出力 " + perTopic + " 退けた行 " + rejectReasons);
        // 送り手は、ふだんから壊れた行を少し混ぜる(途中で切れる、番号が空、量が数でない、時刻の形が違う)。
        // 退けるのはその行だけで、数は manifest の usage_bad_lines と同じ(チャージ・ログ・精算からは退けない)
        long bad = Json.MAPPER.readTree(data.resolve("manifest.json").toFile()).get("counts").get("usage_bad_lines").asLong();
        assertTrue(rejectReasons.keySet().stream().allMatch(k -> k.startsWith("usage.")), "利用記録以外から退けた行が出た: " + rejectReasons);
        assertEquals(bad, rejectReasons.values().stream().mapToLong(Long::longValue).sum(), "退けた行の数が、送り手の混ぜた壊れた行の数と違う: " + rejectReasons);

        // (a) 平文が出力に無いこと
        JsonNode sensitive = Json.MAPPER.readTree(data.resolve("seeded_sensitive.json").toFile());
        Set<String> single = new HashSet<>();
        List<String> multi = new ArrayList<>();
        sensitive.fields().forEachRemaining(e -> {
            if (!e.getValue().isArray()) {
                return;
            }
            for (JsonNode v : e.getValue()) {
                String s = v.asText();
                if (e.getKey().equals("cell_coordinates")) {
                    single.addAll(List.of(s.split(",")));
                } else if (s.matches(".*[\\s,].*")) {
                    multi.add(s.toLowerCase());
                } else {
                    single.add(s.toLowerCase());
                }
            }
        });
        assertTrue(single.size() > 30000, "平文の一覧を読めていない");
        long leaks = 0;
        String firstLeak = null;
        for (OutRecord r : masked) {
            String all = ((r.key == null ? "" : r.key) + " " + r.value).toLowerCase();
            for (String piece : all.split("[\\s\"{}\\[\\]=()<>;']+|,|:(?!\\d)")) {
                String p = piece.replaceAll("^[.:/\\\\-]+|[.:/\\\\-]+$", "");
                if (single.contains(p) || (p.startsWith("+91") && single.contains(p.substring(3)))) {
                    leaks++;
                    firstLeak = firstLeak != null ? firstLeak : r.topic;
                }
            }
            if (r.topic.equals(Topics.RA_LOG)) {
                for (String m : multi) {
                    if (all.contains(m)) {
                        leaks++;
                        firstLeak = firstLeak != null ? firstLeak : r.topic;
                    }
                }
            }
        }
        assertEquals(0, leaks, "平文が出力にある(最初のトピック: " + firstLeak + ")");
        // 属性で渡された値(cell、msisdn)はトークンになり、そのログは退けられていない
        long cellLogs = masked.stream().filter(r -> r.topic.equals(Topics.RA_LOG) && r.value.contains("CELL_LOOKUP_MISS")
                && r.value.contains("\"cell\":\"CELL_") && r.value.contains("\"cell_cluster\":\"C-")).count();
        long balanceLogs = masked.stream().filter(r -> r.topic.equals(Topics.RA_LOG)
                && r.value.contains("BALANCE_QUERY_TIMEOUT") && r.value.contains("XX-CIRCLE")
                && r.value.matches(".*\"msisdn\":\"\\d\\dXX-CIRCLE\\d\\d-SUB_[A-Z2-7]{12}\".*")).count();
        // 期待する件数は、元のログ(logs.txt)の同じ出来事の行の数。どれも退けられずにトークンになって出ていること
        List<String> rawLogs = Files.readAllLines(data.resolve("logs.txt"), StandardCharsets.UTF_8);
        long rawCell = rawLogs.stream().filter(l -> l.contains("event=CELL_LOOKUP_MISS")).count();
        long rawBalance = rawLogs.stream().filter(l -> l.contains("event=BALANCE_QUERY_TIMEOUT")).count();
        assertTrue(rawCell > 0 && rawBalance > 0, "元のログに、確かめる出来事が無い");
        assertEquals(rawCell, cellLogs);
        assertEquals(rawBalance, balanceLogs);

        // (b) checks。料金表を先に、あとは intake が出した順に渡す。
        List<KafkaMsg> ra = new ArrayList<>(tariffMessages(data));
        long offset = ra.size();
        for (OutRecord r : masked) {
            if (!r.topic.equals(Topics.EVAL_LABEL)) {
                ra.add(new KafkaMsg(r.topic, r.key, r.value, null).at(0, offset++));
            }
        }
        ChecksSettings cs = new ChecksSettings();
        List<OutRecord> results = collect(ChecksTopology.build(env(cs, dir, "gen-checks").fromData(ra), cs, Clock.SYSTEM));
        Map<String, String> labels = labels(masked);
        assertMatchesTruth(outcome("GeneratedDataIT 順に届く", results, labels), labels, data, droppedNeToken(data));
    }

    /**
     * 料金表が利用より後に届く(最後に全部、または途中に1つずつ)。料金表を先に渡したときと同じ結果になること。
     * 利用は届いたときの料金表で一度判定され、料金表の版が届いたときに判定し直される。
     */
    @Test
    void t1b_tariffsArrivingLastOrInterleavedGiveTheSameFindings(@TempDir Path dir) throws Exception {
        Path data = dataDir();
        List<OutRecord> masked = masked(dir);
        Map<String, String> labels = labels(masked);
        List<KafkaMsg> tariffs = tariffMessages(data);
        List<KafkaMsg> records = new ArrayList<>();
        long offset = tariffs.size();
        for (OutRecord r : masked) {
            if (!r.topic.equals(Topics.EVAL_LABEL)) {
                records.add(new KafkaMsg(r.topic, r.key, r.value, null).at(0, offset++));
            }
        }
        // 最後に全部
        List<KafkaMsg> last = new ArrayList<>(records);
        last.addAll(tariffs);
        // 途中に、逆順で1つずつ(同じタリフの新しい版が古い版より先に届く)
        List<KafkaMsg> interleaved = new ArrayList<>(records);
        int step = records.size() / (tariffs.size() + 1);
        for (int i = 0; i < tariffs.size(); i++) {
            interleaved.add(Math.min(interleaved.size(), (i + 1) * step + i), tariffs.get(tariffs.size() - 1 - i));
        }
        int n = 0;
        for (List<KafkaMsg> ra : List.of(last, interleaved)) {
            String name = n++ == 0 ? "料金表が最後" : "料金表が途中";
            ChecksSettings cs = new ChecksSettings();
            // 並列度1: 料金表が利用より後に処理されることを確かにする(並列だと、別の経路の料金表が先に着くことがある)
            StreamExecutionEnvironment one = env(cs, dir, "gen-tariff-order-" + n);
            one.setParallelism(1);
            List<OutRecord> results = collect(ChecksTopology.build(one.fromData(ra), cs, Clock.SYSTEM));
            long rejudged = results.stream().filter(r -> r.topic.equals(Topics.RA_FINDING)
                    && r.value.contains("TARIFF_ARRIVED")).count();
            assertTrue(rejudged > 0, name + ": 料金表が後から届いたのに、判定し直した finding が無い");
            assertMatchesTruth(outcome("GeneratedDataIT " + name + "(判定し直し " + rejudged + " 件)", results, labels),
                    labels, data, droppedNeToken(data));
        }
    }

    /** 記録が書いている時刻(無ければ -1)。届いた時刻のまねに使う。 */
    static long eventMs(OutRecord r) {
        JsonNode n = Json.parseOrNull(r.value);
        String field = r.topic.equals(Topics.RA_USAGE) ? "start_time"
                : r.topic.equals(Topics.RA_RECHARGE) || r.topic.equals(Topics.RA_LOG) ? "ts" : null;
        return field == null || n == null || !n.hasNonNull(field) ? -1 : Instant.parse(n.get(field).asText()).toEpochMilli();
    }

    /**
     * 止まっていたあとのまとめ読み。ra.* は14日かけて届いていた(届いた時刻が14日に広がる)が、checks は
     * それを一度に読む。トピックごと・パーティションごとに別々の入力にして、読む速さがそろわないようにする
     * (どれかが何日分も先に進む)。順に届いたときと同じ結果になること、BALANCE_CONTINUITY が残らないこと。
     * 保持期間(7日)は14日より短いので、状態の掃除も実際に動く。
     */
    @Test
    void t2_backlogReadWithTopicsDaysApartGivesTheSameFindings(@TempDir Path dir) throws Exception {
        Path data = dataDir();
        List<OutRecord> masked = masked(dir);
        int partitions = 4;
        // トピック・パーティションごとの並び。届いた時刻は、intake が出した順に進む時計(それまでの記録の時刻の最大)。
        Map<String, List<KafkaMsg>> splits = new TreeMap<>();
        long arrival = 0;
        long offset = 0;
        for (OutRecord r : masked) {
            if (r.topic.equals(Topics.EVAL_LABEL)) {
                continue;
            }
            arrival = Math.max(arrival, eventMs(r));
            int partition = r.key == null ? 0 : (r.key.hashCode() & 0x7fffffff) % partitions;
            KafkaMsg m = new KafkaMsg(r.topic, r.key, r.value, arrival).at(partition, offset++);
            splits.computeIfAbsent(r.topic + "-" + partition, k -> new ArrayList<>()).add(m);
        }
        ChecksSettings cs = new ChecksSettings();
        StreamExecutionEnvironment env = env(cs, dir, "gen-checks-backlog");
        // lineNo の欄を、届いた時刻を運ぶのに借りている(ra.* には行番号のヘッダが無い)
        WatermarkStrategy<KafkaMsg> progress = WatermarkStrategy.<KafkaMsg>forMonotonousTimestamps()
                .withTimestampAssigner((m, ts) -> m.lineNo == null ? 0L : m.lineNo);
        DataStream<KafkaMsg> in = env.fromData(tariffMessages(data)).assignTimestampsAndWatermarks(progress);
        // チャージ、ログ、ファイル、精算を先に、利用を最後につなぐ(並びの順は読む速さを決めないが、偏らせておく)
        List<String> order = new ArrayList<>(splits.keySet());
        order.sort(Comparator.comparing((String k) -> k.startsWith(Topics.RA_USAGE)).thenComparing(k -> k));
        for (String k : order) {
            in = in.union(env.fromData(splits.get(k)).assignTimestampsAndWatermarks(progress));
        }
        List<OutRecord> results = collect(ChecksTopology.build(in, cs, Clock.SYSTEM));
        Map<String, String> labels = labels(masked);
        assertMatchesTruth(outcome("GeneratedDataIT まとめ読み(トピックごとに別々)", results, labels), labels, data,
                droppedNeToken(data));
    }

    /**
     * 実物の Kafka に入っている ra.*(パーティション4つ)を、本番と同じ入力の定義で読む。
     * 動かし方: Kafka を起動し、-Dra.replay.bootstrap=localhost:9092 を付ける。付いていなければ飛ばす。
     * 読むだけで、何も書かない(コンシューマグループも使い捨て)。
     */
    @Test
    void t3_replayFromKafkaTopics(@TempDir Path dir) throws Exception {
        String bootstrap = System.getProperty("ra.replay.bootstrap");
        Assumptions.assumeTrue(bootstrap != null && !bootstrap.isEmpty(),
                "-Dra.replay.bootstrap が無いので飛ばす(実物の Kafka に入っている ra.* を読むテスト)");
        Path data = dataDir();
        ChecksSettings cs = new ChecksSettings();
        cs.kafkaBootstrap = bootstrap;
        String group = "ra-replay-it-" + System.currentTimeMillis();
        StreamExecutionEnvironment env = env(cs, dir, "gen-checks-kafka");
        // 本番(ChecksJob.define)と同じ分け方: 進み具合は利用とチャージのパーティションだけで決める
        java.util.function.Function<List<String>, KafkaSource<KafkaMsg>> source = topics -> KafkaSource.<KafkaMsg>builder()
                .setBootstrapServers(bootstrap).setGroupId(group).setTopics(topics)
                .setStartingOffsets(OffsetsInitializer.earliest()).setBounded(OffsetsInitializer.latest())
                .setProperty("isolation.level", "read_committed")
                .setDeserializer(new KafkaIo.MsgDeserializer()).build();
        DataStream<KafkaMsg> in = env.fromSource(source.apply(ChecksJob.SUBSCRIBER_TOPICS), ChecksJob.arrivalProgress(),
                "ra-usage-recharge")
                .union(env.fromSource(source.apply(ChecksJob.OTHER_TOPICS), ChecksJob.unconstrained(), "ra-other"),
                        env.fromSource(source.apply(List.of(Topics.RA_TARIFF)), ChecksJob.unconstrained(), "ra-tariff"));
        List<OutRecord> results = collect(ChecksTopology.build(in, cs, Clock.SYSTEM));

        StreamExecutionEnvironment labelEnv = env(cs, dir, "gen-labels-kafka");
        KafkaSource<KafkaMsg> labelSource = KafkaSource.<KafkaMsg>builder()
                .setBootstrapServers(bootstrap).setGroupId(group).setTopics(Topics.EVAL_LABEL)
                .setStartingOffsets(OffsetsInitializer.earliest()).setBounded(OffsetsInitializer.latest())
                .setProperty("isolation.level", "read_committed")
                .setDeserializer(new KafkaIo.MsgDeserializer()).build();
        List<OutRecord> labelRecords = collect(labelEnv.fromSource(labelSource, WatermarkStrategy.noWatermarks(), "labels")
                .map(m -> new OutRecord(m.topic, m.key, m.value)).returns(TypeInformation.of(OutRecord.class)));
        Map<String, String> labels = labels(labelRecords);
        System.out.println("GeneratedDataIT Kafka から読んだ印 " + labels.size() + " 件");
        // マスクの鍵はその環境のものなので、装置のトークンは比べない(件数だけ)
        assertMatchesTruth(outcome("GeneratedDataIT Kafka の ra.* を読む", results, labels), labels, data, null);
    }

    static List<JsonNode> byControl(List<JsonNode> open, String control) {
        return open.stream().filter(f -> f.get("control").asText().equals(control)).collect(Collectors.toList());
    }
}
