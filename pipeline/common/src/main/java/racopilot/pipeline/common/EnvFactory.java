package racopilot.pipeline.common;

import java.nio.file.Paths;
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
        }
        c.setString("restart-strategy.type", "exponential-delay");
        c.setString("parallelism.default", Integer.toString(s.parallelism));
        // Kryo に落ちる型を作らない。型が合わなければ起動時に失敗させる。
        c.setString("pipeline.generic-types", "false");
        if (s.restorePath != null && !s.restorePath.isBlank()) {
            c.setString("execution.state-recovery.path", toUri(s.restorePath));
        }
        return c;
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
