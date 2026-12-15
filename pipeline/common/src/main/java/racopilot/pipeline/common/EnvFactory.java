package racopilot.pipeline.common;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Comparator;
import java.util.Optional;
import java.util.stream.Stream;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;

/**
 * 実行環境を作る。チェックポイント、状態のストレージ、再起動の方針をここで決める。
 */
public final class EnvFactory {
    private EnvFactory() {}

    public static Configuration configuration(JobSettings s, String jobName) {
        Configuration c = new Configuration();
        c.setString("execution.checkpointing.interval", s.checkpointIntervalMs + " ms");
        c.setString("execution.checkpointing.mode", "EXACTLY_ONCE");
        c.setString("execution.checkpointing.storage", "filesystem");
        c.setString("execution.checkpointing.dir", toUri(s.checkpointDir) + "/" + jobName);
        // 止めてもチェックポイントを残す。次の起動で続きから読むため。
        c.setString("execution.checkpointing.externalized-checkpoint-retention", "RETAIN_ON_CANCELLATION");
        c.setString("execution.checkpointing.num-retained", "2");
        c.setString("state.backend.type", "rocksdb".equals(s.stateBackend) ? "rocksdb" : "hashmap");
        if ("rocksdb".equals(s.stateBackend)) {
            c.setString("execution.checkpointing.incremental", "true");
            // 「そのキーは無い」と分かる読み出し(再送の確かめ、初めての指紋や台帳の項目)を、ファイルを開かずに終える。
            c.setString("state.backend.rocksdb.use-bloom-filter", "true");
        }
        c.setString("restart-strategy.type", "exponential-delay");
        c.setString("parallelism.default", Integer.toString(s.parallelism));
        // Kryo に落ちる型を作らない。型が合わなければ起動時に失敗させる。
        c.setString("pipeline.generic-types", "false");
        if (s.restorePath != null && !s.restorePath.isBlank()) {
            String from = LATEST.equals(s.restorePath)
                    ? latestCheckpoint(s.checkpointDir, jobName).map(Path::toString).orElse(null)
                    : s.restorePath;
            if (from != null) {
                c.setString("execution.state-recovery.path", toUri(from));
            }
        }
        return c;
    }

    /** RESTORE_PATH にこれを書くと、このジョブの置き場にある最新のチェックポイントから続ける(1つも無ければ新規)。 */
    public static final String LATEST = "latest";

    /**
     * このジョブの置き場(checkpointDir/ジョブ名/ジョブ ID/chk-N)で、書き終えた(_metadata がある)チェックポイントのうち
     * 最も新しいもの。置き場はファイルのパスか file: の URI だけを扱う。
     */
    public static Optional<Path> latestCheckpoint(String checkpointDir, String jobName) {
        String base = toUri(checkpointDir);
        if (!base.startsWith("file:")) {
            throw new IllegalArgumentException("RESTORE_PATH=latest は、ファイルの置き場のときだけ使える: " + base);
        }
        Path root = Paths.get(URI.create(base)).resolve(jobName);
        if (!Files.isDirectory(root)) {
            return Optional.empty();
        }
        try (Stream<Path> found = Files.find(root, 3, (p, a) -> a.isRegularFile()
                && p.getFileName().toString().equals("_metadata")
                && p.getParent().getFileName().toString().startsWith("chk-"))) {
            return found.max(Comparator.comparing(EnvFactory::modified)).map(Path::getParent);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static long modified(Path p) {
        try {
            return Files.getLastModifiedTime(p).toMillis();
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    /** クラスタに投入するとき。 */
    public static StreamExecutionEnvironment cluster(JobSettings s, String jobName) {
        return StreamExecutionEnvironment.getExecutionEnvironment(configuration(s, jobName));
    }

    /** パスを URI にする。 */
    public static String toUri(String pathOrUri) {
        if (pathOrUri.matches("^[A-Za-z][A-Za-z0-9+.-]+://.*") || pathOrUri.startsWith("file:/")) {
            return pathOrUri;
        }
        String uri = Paths.get(pathOrUri).toAbsolutePath().normalize().toUri().toString();
        return uri.endsWith("/") ? uri.substring(0, uri.length() - 1) : uri;
    }
}
