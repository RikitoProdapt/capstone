package racopilot.pipeline.common;

import java.io.Serializable;
import java.util.Map;

/**
 * どのジョブにも共通の設定。環境変数から読む。
 * マスクの鍵や参照表の場所はここに置かない(intake だけが持つ)。
 */
public class JobSettings implements Serializable {
    private static final long serialVersionUID = 1L;

    public String kafkaBootstrap = "localhost:9092";
    public int parallelism = 1;
    /** チェックポイントのストレージ(URI かパス)。ジョブ名のサブディレクトリを切る。 */
    public String checkpointDir = "data/runtime/flink/checkpoints";
    public long checkpointIntervalMs = 10_000L;
    /** rocksdb か hashmap。 */
    public String stateBackend = "rocksdb";
    /** Kafka のトランザクションの期限。チェックポイント間隔より十分長くする。 */
    public long transactionTimeoutMs = 900_000L;
    /** 再開に使うチェックポイント(またはセーブポイント)。空なら新規。 */
    public String restorePath;

    public static JobSettings fromEnv(Map<String, String> env) {
        JobSettings s = new JobSettings();
        s.kafkaBootstrap = str(env, "KAFKA_BOOTSTRAP", s.kafkaBootstrap);
        s.parallelism = (int) num(env, "PIPELINE_PARALLELISM", s.parallelism);
        s.checkpointDir = str(env, "CHECKPOINT_DIR", s.checkpointDir);
        s.checkpointIntervalMs = num(env, "CHECKPOINT_INTERVAL_MS", s.checkpointIntervalMs);
        s.stateBackend = str(env, "STATE_BACKEND", s.stateBackend).toLowerCase();
        s.transactionTimeoutMs = num(env, "KAFKA_TRANSACTION_TIMEOUT_MS", s.transactionTimeoutMs);
        // トランザクションはチェックポイントの間ずっと開いている。期限が間隔より短いと、確定の前に必ず切れる。
        if (s.transactionTimeoutMs <= s.checkpointIntervalMs) {
            throw new IllegalArgumentException("KAFKA_TRANSACTION_TIMEOUT_MS は CHECKPOINT_INTERVAL_MS より長くする");
        }
        s.restorePath = str(env, "RESTORE_PATH", null);
        return s;
    }

    public static String str(Map<String, String> env, String name, String dflt) {
        String v = env.get(name);
        return v == null || v.isBlank() ? dflt : v.trim();
    }

    public static long num(Map<String, String> env, String name, long dflt) {
        String v = env.get(name);
        if (v == null || v.isBlank()) {
            return dflt;
        }
        try {
            return Long.parseLong(v.trim());
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException("環境変数 " + name + " は整数で指定する");
        }
    }
}
