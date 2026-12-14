package racopilot.pipeline.checks;

import java.util.Map;
import racopilot.pipeline.common.JobSettings;

/**
 * checks の設定。マスクの鍵や参照表に関する項目は持たない(マスク済みの側だけで動く)。
 * ここにあるのは状態をどれだけ残すかという容量の設定で、検知の判定に使うしきい値ではない。
 */
public class ChecksSettings extends JobSettings {
    private static final long serialVersionUID = 1L;

    /**
     * 加入者ごと・装置ごとの状態(重複の確認、残高の台帳など)を残す長さ。
     * 加入者ごとの状態は「届いた時刻」(Kafka が記録に付けた時刻)で測り、基準は全パーティションの進み具合
     * (ウォーターマーク)。装置ごとの状態は、そのキーに届いた記録の時刻で測る。
     */
    public long retentionHours = 168;
    /** この秒数のあいだ記録の無いパーティションは、進み具合の計算から外す(掃除を止めないため)。 */
    public long sourceIdleSeconds = 60;
    /** 精算の突き合わせ(相手・日ごと)の状態を残す日数。最後に触ってからの実時間。 */
    public long settlementTtlDays = 45;
    /** アラームの足し込みの状態を残す日数。最後に触ってからの実時間。 */
    public long alarmTtlDays = 30;
    /** 退けた行の重複確認(ファイルごと)を残す日数。最後に触ってからの実時間。 */
    public long rejectTtlDays = 7;
    public String groupId = "ra-checks";
    public String transactionalIdPrefix = "ra-checks";

    public long retentionMs() {
        return retentionHours * 3_600_000L;
    }

    public static ChecksSettings fromEnv(Map<String, String> env) {
        ChecksSettings s = new ChecksSettings();
        JobSettings base = JobSettings.fromEnv(env);
        s.kafkaBootstrap = base.kafkaBootstrap;
        s.parallelism = base.parallelism;
        s.checkpointDir = base.checkpointDir;
        s.checkpointIntervalMs = base.checkpointIntervalMs;
        s.stateBackend = base.stateBackend;
        s.transactionTimeoutMs = base.transactionTimeoutMs;
        s.restorePath = str(env, "CHECKS_RESTORE_PATH", base.restorePath);
        s.retentionHours = num(env, "CHECKS_RETENTION_HOURS", s.retentionHours);
        s.settlementTtlDays = num(env, "CHECKS_SETTLEMENT_TTL_DAYS", s.settlementTtlDays);
        s.alarmTtlDays = num(env, "CHECKS_ALARM_TTL_DAYS", s.alarmTtlDays);
        s.rejectTtlDays = num(env, "CHECKS_REJECT_TTL_DAYS", s.rejectTtlDays);
        s.sourceIdleSeconds = num(env, "CHECKS_SOURCE_IDLE_SECONDS", s.sourceIdleSeconds);
        s.groupId = str(env, "CHECKS_GROUP_ID", s.groupId);
        s.transactionalIdPrefix = str(env, "CHECKS_TRANSACTIONAL_ID_PREFIX", s.transactionalIdPrefix);
        return s;
    }
}
