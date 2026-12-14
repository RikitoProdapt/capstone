package racopilot.pipeline.intake;

import java.util.Map;
import racopilot.pipeline.common.JobSettings;

/** intake の設定。鍵ファイルと参照表の場所は clear zone のこのジョブだけが持つ。 */
public class IntakeSettings extends JobSettings {
    private static final long serialVersionUID = 1L;

    /** マスク用の鍵ファイル。中身はジョブの定義に入れず、処理役が起動時に読む。 */
    public String maskKeyFile;
    public String refDir = "data/landing/ref";
    /** 末尾行が来ないファイルの文脈を消すまでの時間(最後に触ってから。実時間)。 */
    public long fileContextTtlHours = 168;
    /**
     * 記録の時刻が、届いた時刻よりこれ以上先なら行を退ける(入力の検証。検知のしきい値ではない)。
     * 事業者の装置と取り込みの時計のずれとして認める幅。NTP で合わせた装置どうしなら数秒なので、既定は 5分。
     */
    public long maxClockAheadSeconds = 300;
    public String groupId = "ra-intake";
    public String transactionalIdPrefix = "ra-intake";

    public static IntakeSettings fromEnv(Map<String, String> env) {
        IntakeSettings s = new IntakeSettings();
        JobSettings base = JobSettings.fromEnv(env);
        s.kafkaBootstrap = base.kafkaBootstrap;
        s.parallelism = base.parallelism;
        s.checkpointDir = base.checkpointDir;
        s.checkpointIntervalMs = base.checkpointIntervalMs;
        s.stateBackend = base.stateBackend;
        s.transactionTimeoutMs = base.transactionTimeoutMs;
        s.restorePath = str(env, "INTAKE_RESTORE_PATH", base.restorePath);
        s.maskKeyFile = str(env, "MASK_KEY_FILE", null);
        s.refDir = str(env, "REF_DIR", s.refDir);
        s.fileContextTtlHours = num(env, "INTAKE_FILE_CONTEXT_TTL_HOURS", s.fileContextTtlHours);
        s.maxClockAheadSeconds = num(env, "INTAKE_MAX_CLOCK_AHEAD_SECONDS", s.maxClockAheadSeconds);
        s.groupId = str(env, "INTAKE_GROUP_ID", s.groupId);
        s.transactionalIdPrefix = str(env, "INTAKE_TRANSACTIONAL_ID_PREFIX", s.transactionalIdPrefix);
        if (s.maskKeyFile == null) {
            throw new IllegalArgumentException("MASK_KEY_FILE が設定されていない");
        }
        return s;
    }
}
