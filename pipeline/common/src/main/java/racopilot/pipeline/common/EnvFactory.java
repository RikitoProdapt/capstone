package racopilot.pipeline.common;

import java.nio.file.Paths;
import org.apache.flink.configuration.Configuration;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;

/**
 * 実行環境を作る。チェックポイント、状態の置き場、再起動の方針をここで決める。
 * クラスタでも埋め込みでも同じ設定を使う。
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

    /**
     * RocksDB のネイティブライブラリをこの環境で読めるか。
     * Windows では依存する DLL が無くて読めないことがある。そのときは hashmap を使う。
     */
    public static synchronized boolean rocksDbAvailable() {
        // 結果を覚えておく。読み込みに一度失敗したあとでもう一度呼ぶと、RocksDB 側が待ち続けるため。
        if (rocksDbLoadable == null) {
            try {
                org.rocksdb.RocksDB.loadLibrary();
                rocksDbLoadable = Boolean.TRUE;
            } catch (Throwable t) {
                rocksDbLoadable = Boolean.FALSE;
            }
        }
        return rocksDbLoadable;
    }

    private static Boolean rocksDbLoadable;

    /** クラスタに投入するとき。 */
    public static StreamExecutionEnvironment cluster(JobSettings s, String jobName) {
        return StreamExecutionEnvironment.getExecutionEnvironment(configuration(s, jobName));
    }

    /** 同じ JVM に埋め込むとき。画面(web UI)は起動しない。 */
    public static StreamExecutionEnvironment embedded(JobSettings s, String jobName) {
        Configuration c = configuration(s, jobName);
        c.setString("rest.bind-port", "0");
        c.setString("taskmanager.memory.network.min", "64 mb");
        c.setString("taskmanager.memory.network.max", "64 mb");
        return StreamExecutionEnvironment.createLocalEnvironment(s.parallelism, c);
    }

    /** パスを URI にする。Windows のパス(C:\...)も file:///C:/... にする。 */
    public static String toUri(String pathOrUri) {
        if (pathOrUri.matches("^[A-Za-z][A-Za-z0-9+.-]+://.*") || pathOrUri.startsWith("file:/")) {
            return pathOrUri;
        }
        String uri = Paths.get(pathOrUri).toAbsolutePath().normalize().toUri().toString();
        return uri.endsWith("/") ? uri.substring(0, uri.length() - 1) : uri;
    }
}
