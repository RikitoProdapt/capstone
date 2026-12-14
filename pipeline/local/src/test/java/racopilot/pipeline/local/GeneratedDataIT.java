package racopilot.pipeline.local;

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
import org.junit.jupiter.api.Test;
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
 * (b) 正解(ground_truth.json と eval.label)どおりに確定側の control が出ること、印の無い記録に出ていないこと。
 * 正解とラベルを読むのはこのテスト(評価)だけで、checks には渡さない。
 */
class GeneratedDataIT {
    @RegisterExtension
    static final MiniClusterExtension FLINK = new MiniClusterExtension(new MiniClusterResourceConfiguration.Builder()
            .setNumberTaskManagers(1).setNumberSlotsPerTaskManager(2).build());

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
        while (p != null && !Files.exists(p.resolve("docs/contracts.md"))) {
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
        s.stateBackend = EnvFactory.rocksDbAvailable() ? "rocksdb" : "hashmap";
        s.parallelism = 2;
        Configuration conf = EnvFactory.configuration(s, name);
        conf.setString("restart-strategy.type", "none");
        StreamExecutionEnvironment env = StreamExecutionEnvironment.getExecutionEnvironment(conf);
        env.setParallelism(2);
        return env;
    }

    @Test
    void generatedDatasetThroughIntakeAndChecks(@TempDir Path dir) throws Exception {
        Path root = repoRoot();
        Assumptions.assumeTrue(root != null && Files.isDirectory(root.resolve("data/generated/usage")),
                "data/generated が無いので飛ばす。先に simulator で `uv run python -m opsim.generate --seed 7 --out data/generated` を実行すること");
        Path data = root.resolve("data/generated");
        Path ref = root.resolve("data/landing/ref");
        JsonNode truth = Json.MAPPER.readTree(data.resolve("ground_truth.json").toFile());

        // ---------- intake ----------
        IntakeSettings is = new IntakeSettings();
        Files.writeString(dir.resolve("mask.key"), "test-key-not-for-production\n");
        is.maskKeyFile = dir.resolve("mask.key").toString();
        is.refDir = ref.toString();
        List<KafkaMsg> op = operatorMessages(data);
        List<OutRecord> masked = collect(IntakeTopology.build(env(is, dir, "gen-intake").fromData(op), is, Clock.SYSTEM));

        Map<String, Long> perTopic = masked.stream().collect(Collectors.groupingBy(r -> r.topic, TreeMap::new, Collectors.counting()));
        Map<String, Long> rejectReasons = masked.stream().filter(r -> r.topic.equals(Topics.RA_REJECT))
                .collect(Collectors.groupingBy(r -> Json.parseOrNull(r.value).get("source").asText() + "/"
                        + Json.parseOrNull(r.value).get("reason").asText(), TreeMap::new, Collectors.counting()));
        System.out.println("GeneratedDataIT 入力 " + op.size() + " 件 → 出力 " + perTopic + " 退けた行 " + rejectReasons);
        assertEquals(Map.of(), rejectReasons, "書式どおりのファイルから退けた行が出た");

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
        assertEquals(100, cellLogs);
        assertEquals(102, balanceLogs);

        // ---------- checks ----------
        List<KafkaMsg> ra = new ArrayList<>();
        long offset = 0;
        for (JsonNode t : Json.MAPPER.readTree(data.resolve("tariffs.json").toFile())) {
            // 文書どおりの料金表を ra.tariff の形で渡す(項目は同じ。docintake が PDF から作るものの代わり)
            ra.add(new KafkaMsg(Topics.RA_TARIFF, t.get("tariff_id").asText(), Json.write(t), null).at(0, offset++));
        }
        Map<String, String> labels = new HashMap<>();
        for (OutRecord r : masked) {
            if (r.topic.equals(Topics.EVAL_LABEL)) {
                JsonNode n = Json.parseOrNull(r.value);
                labels.put(n.get("record_id").asText(), n.get("gt_incident_id").asText());
            } else {
                ra.add(new KafkaMsg(r.topic, r.key, r.value, null).at(0, offset++));
            }
        }
        ChecksSettings cs = new ChecksSettings();
        List<OutRecord> results = collect(ChecksTopology.build(env(cs, dir, "gen-checks").fromData(ra), cs, Clock.SYSTEM));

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
        List<JsonNode> open = findings.values().stream()
                .filter(n -> !n.get("detail").get("status").asText().equals("resolved")).collect(Collectors.toList());

        // control ごとの件数。利用の記録に付く control は、印(eval.label)の有無で分ける。
        Map<String, long[]> perControl = new TreeMap<>();
        Map<String, Map<String, Long>> byIncident = new TreeMap<>();
        for (JsonNode f : open) {
            String control = f.get("control").asText();
            long[] c = perControl.computeIfAbsent(control, k -> new long[3]);
            c[0]++;
            if (f.get("ref_type").asText().equals("usage") && !control.equals("PARSE_REJECT")) {
                String label = labels.get(f.get("ref_id").asText());
                c[label != null ? 1 : 2]++;
                byIncident.computeIfAbsent(control, k -> new TreeMap<>()).merge(String.valueOf(label), 1L, Long::sum);
            }
        }
        StringBuilder report = new StringBuilder("GeneratedDataIT control ごとの件数(開いている finding / うち印あり / 印なし)\n");
        perControl.forEach((k, c) -> report.append(String.format("  %-22s %6d %6d %6d  %s%n", k, c[0], c[1], c[2],
                byIncident.getOrDefault(k, Map.of()))));
        Map<String, Long> resolved = findings.values().stream()
                .filter(n -> n.get("detail").get("status").asText().equals("resolved"))
                .collect(Collectors.groupingBy(n -> n.get("control").asText(), TreeMap::new, Collectors.counting()));
        report.append("  解消済みの finding ").append(resolved).append("、アラーム ")
                .append(alarms.values().stream().filter(a -> a.get("count").asLong() > 0).count()).append(" 件(open) / ")
                .append(alarms.size()).append(" 件(全部)\n");
        System.out.print(report);
        Files.writeString(Paths.get("target/generated-data-report.txt"), report.toString());

        // (b) 正解どおりに出ていること
        Map<String, JsonNode> incident = new HashMap<>();
        truth.get("incidents").forEach(i -> incident.put(i.get("gt_incident_id").asText(), i));
        Masker masker = new Masker("test-key-not-for-production".getBytes(StandardCharsets.UTF_8), RefTables.empty());

        // INC-GT-1: 名指しされたタリフの RATING_MISMATCH
        String badTariff = incident.get("INC-GT-1").get("dims").get("tariff_id").asText();
        List<JsonNode> mismatch = byControl(open, "RATING_MISMATCH");
        assertEquals(incident.get("INC-GT-1").get("expected_controls").get("RATING_MISMATCH").asLong(),
                mismatch.stream().filter(f -> "INC-GT-1".equals(labels.get(f.get("ref_id").asText()))
                        && f.get("dims").get("tariff_id").asText().equals(badTariff)).count());
        double over = mismatch.stream().filter(f -> "INC-GT-1".equals(labels.get(f.get("ref_id").asText())))
                .mapToDouble(f -> f.get("delta").asDouble()).sum();
        assertEquals(incident.get("INC-GT-1").get("expected_over_amount").asDouble(), over, 0.005);

        // INC-GT-3: DUPLICATE_CHARGE
        assertEquals(incident.get("INC-GT-3").get("expected_controls").get("DUPLICATE_CHARGE").asLong(),
                byControl(open, "DUPLICATE_CHARGE").stream()
                        .filter(f -> "INC-GT-3".equals(labels.get(f.get("ref_id").asText()))).count());

        // INC-GT-4: 相手先の UNRATED_USAGE と、精算の不一致
        String partner = incident.get("INC-GT-4").get("dims").get("partner_id").asText();
        assertEquals(incident.get("INC-GT-4").get("expected_controls").get("UNRATED_USAGE").asLong(),
                byControl(open, "UNRATED_USAGE").stream().filter(f -> "INC-GT-4".equals(labels.get(f.get("ref_id").asText()))
                        && partner.equals(f.get("dims").get("partner_id").asText())).count());
        assertEquals(incident.get("INC-GT-4").get("expected_controls").get("SETTLEMENT_MISMATCH").asLong(),
                byControl(open, "SETTLEMENT_MISMATCH").stream()
                        .filter(f -> partner.equals(f.get("dims").get("partner_id").asText())).count());

        // INC-GT-5: C-118 の INVALID_ZERO_RATING
        assertEquals(incident.get("INC-GT-5").get("expected_controls").get("INVALID_ZERO_RATING").asLong(),
                byControl(open, "INVALID_ZERO_RATING").stream()
                        .filter(f -> "INC-GT-5".equals(labels.get(f.get("ref_id").asText()))
                                && f.get("dims").get("cell_cluster").asText().equals("C-118")).count());

        // INC-GT-2: 落とした装置のファイル系の control
        String droppedNe = masker.host(incident.get("INC-GT-2").get("dims").get("ne_host").asText());
        JsonNode expected2 = incident.get("INC-GT-2").get("expected_controls");
        for (String control : List.of("FILE_COUNT_MISMATCH", "MEDIATION_IN_OUT_DIFF", "FILE_SEQUENCE_GAP")) {
            assertEquals(expected2.get(control).asLong(), byControl(open, control).stream()
                    .filter(f -> droppedNe.equals(f.get("dims").get("ne_token").asText())).count(), control);
        }

        // 印の無い記録・正解に無い場所には出ていないこと
        perControl.forEach((k, c) -> assertEquals(0, c[2], k + " が印の無い記録に出ている"));
        for (String control : List.of("FILE_COUNT_MISMATCH", "MEDIATION_IN_OUT_DIFF", "FILE_SEQUENCE_GAP")) {
            assertEquals(expected2.get(control).asLong(), perControl.getOrDefault(control, new long[3])[0], control);
        }
        assertEquals(incident.get("INC-GT-4").get("expected_controls").get("SETTLEMENT_MISMATCH").asLong(),
                perControl.getOrDefault("SETTLEMENT_MISMATCH", new long[3])[0]);
        for (String control : List.of("RECHARGE_ARITHMETIC", "BALANCE_CONTINUITY", "PARSE_REJECT")) {
            assertEquals(0, perControl.getOrDefault(control, new long[3])[0], control + " は正解に無い");
        }
    }

    static List<JsonNode> byControl(List<JsonNode> open, String control) {
        return open.stream().filter(f -> f.get("control").asText().equals(control)).collect(Collectors.toList());
    }
}
