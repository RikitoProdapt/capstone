package racopilot.pipeline.local;

import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.apache.flink.core.execution.JobClient;
import org.apache.flink.streaming.api.environment.StreamExecutionEnvironment;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import racopilot.pipeline.checks.ChecksJob;
import racopilot.pipeline.checks.ChecksSettings;
import racopilot.pipeline.common.CheckpointLocator;
import racopilot.pipeline.common.EnvFactory;
import racopilot.pipeline.common.JobSettings;
import racopilot.pipeline.intake.IntakeJob;
import racopilot.pipeline.intake.IntakeSettings;

/**
 * コンテナなしで動かすための入口。intake と checks を、同じ JVM の中の別々のジョブとして起動する。
 * 画面(web UI)は起動しない。ジョブの定義はクラスタに投入するものと同じ。
 *
 * <p>止めて起動し直したときは、残っている最も新しいチェックポイントから続ける
 * (状態と Kafka の読み取り位置が一緒に戻るので、二重に数えない)。
 * RocksDB を読めない環境では hashmap に切り替える。
 */
public final class LocalRunner {
    private LocalRunner() {}

    private static final Logger LOG = LoggerFactory.getLogger(LocalRunner.class);

    public static void main(String[] args) throws Exception {
        Map<String, String> env = System.getenv();
        String jobs = JobSettings.str(env, "LOCAL_JOBS", "intake,checks");
        List<JobClient> clients = new ArrayList<>();

        if (jobs.contains("intake")) {
            IntakeSettings s = IntakeSettings.fromEnv(env);
            prepare(s, IntakeJob.NAME);
            StreamExecutionEnvironment e = EnvFactory.embedded(s, IntakeJob.NAME);
            IntakeJob.define(e, s);
            clients.add(e.executeAsync(IntakeJob.NAME));
        }
        if (jobs.contains("checks")) {
            ChecksSettings s = ChecksSettings.fromEnv(env);
            prepare(s, ChecksJob.NAME);
            StreamExecutionEnvironment e = EnvFactory.embedded(s, ChecksJob.NAME);
            ChecksJob.define(e, s);
            clients.add(e.executeAsync(ChecksJob.NAME));
        }
        for (JobClient c : clients) {
            LOG.info("ジョブを起動した: {}", c.getJobID());
        }
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            for (JobClient c : clients) {
                try {
                    c.cancel().get();
                } catch (Exception ignored) {
                    // 終了中。チェックポイントは残してある。
                }
            }
        }));
        // どれかのジョブが終わる(失敗する)まで待つ
        for (JobClient c : clients) {
            c.getJobExecutionResult().get();
        }
    }

    /** 状態の置き場と、再開に使うチェックポイントを決める。 */
    private static void prepare(JobSettings s, String jobName) {
        if ("rocksdb".equals(s.stateBackend) && !EnvFactory.rocksDbAvailable()) {
            LOG.warn("{}: RocksDB をこの環境で読めないので、状態の置き場を hashmap にする", jobName);
            s.stateBackend = "hashmap";
        }
        if (s.restorePath == null && !s.checkpointDir.contains("://")) {
            Path dir = Paths.get(s.checkpointDir).resolve(jobName);
            Optional<Path> latest = CheckpointLocator.latest(dir);
            if (latest.isPresent()) {
                s.restorePath = latest.get().toString();
                LOG.info("{}: チェックポイントから続ける: {}", jobName, s.restorePath);
            } else {
                LOG.info("{}: チェックポイントが無いので新しく始める", jobName);
            }
        }
    }
}
