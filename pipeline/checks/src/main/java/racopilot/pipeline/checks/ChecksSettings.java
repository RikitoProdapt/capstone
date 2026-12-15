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
    /**
     * 加入者ごとの検査が、再送の確かめ・重複課金の fingerprint ・残高の ledger entry を持つ長さ(届いた時刻で測る)。
     * これより遅れて届いた記録は、流れの中の検査には反映されない(ADR 0011)。仮の値で、本番の値は事業者の遅延と再送の実態で決める。
     * 状態の大きさはこの長さ × 毎秒の件数で決まる。
     */
    public long subscriberWindowMinutes = 60;      // 1 時間(2026-12-15 に本人が決めた。ADR 0011)
    /**
     * 加入者ごとの状態を、実時間でいつまで残すか。記録が来なくなった加入者の状態を片付けるためだけのもの。
     * 保持期間の2倍以上にする(それより短い値は起動時に断る)。
     */
    public long stateTtlDays = 30;
    /** 状態なしで始めるときの読み始め。earliest(既定)か committed。 */
    public String startFrom = "earliest";

    public long stateTtlMs() {
        return stateTtlDays * 86_400_000L;
    }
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

    public long subscriberWindowMs() {
        return subscriberWindowMinutes * 60_000L;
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
        s.subscriberWindowMinutes = num(env, "CHECKS_SUBSCRIBER_WINDOW_MINUTES", s.subscriberWindowMinutes);
        s.settlementTtlDays = num(env, "CHECKS_SETTLEMENT_TTL_DAYS", s.settlementTtlDays);
        s.alarmTtlDays = num(env, "CHECKS_ALARM_TTL_DAYS", s.alarmTtlDays);
        s.rejectTtlDays = num(env, "CHECKS_REJECT_TTL_DAYS", s.rejectTtlDays);
        s.stateTtlDays = num(env, "CHECKS_STATE_TTL_DAYS", s.stateTtlDays);
        if (s.stateTtlMs() < 2 * Math.max(s.retentionMs(), s.subscriberWindowMs())) {
            throw new IllegalArgumentException(
                    "CHECKS_STATE_TTL_DAYS は CHECKS_RETENTION_HOURS と CHECKS_SUBSCRIBER_WINDOW_MINUTES の2倍以上にする");
        }
        s.startFrom = str(env, "CHECKS_START_FROM", s.startFrom).toLowerCase();
        if (!s.startFrom.equals("earliest") && !s.startFrom.equals("committed")) {
            throw new IllegalArgumentException("CHECKS_START_FROM は earliest か committed");
        }
        s.groupId = str(env, "CHECKS_GROUP_ID", s.groupId);
        s.transactionalIdPrefix = str(env, "CHECKS_TRANSACTIONAL_ID_PREFIX", s.transactionalIdPrefix);
        return s;
    }
}
