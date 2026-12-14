package racopilot.pipeline.common;

/** トピック名。docs/contracts.md 4.1 と 5 章。 */
public final class Topics {
    private Topics() {}

    // 事業者側(平文)。intake だけが読む。
    public static final String OP_USAGE_CSV = "op.usage.csv";
    public static final String OP_USAGE_FW = "op.usage.fw";
    public static final String OP_RECHARGE = "op.recharge";
    public static final String OP_LOG = "op.log";
    public static final String OP_SETTLEMENT = "op.settlement";

    // マスク済み
    public static final String RA_USAGE = "ra.usage";
    public static final String RA_RECHARGE = "ra.recharge";
    public static final String RA_FILE = "ra.file";
    public static final String RA_LOG = "ra.log";
    public static final String RA_SETTLEMENT = "ra.settlement";
    public static final String RA_REJECT = "ra.reject";
    public static final String RA_TARIFF = "ra.tariff";
    public static final String RA_FINDING = "ra.finding";
    public static final String RA_ALARM = "ra.alarm";

    // 評価専用
    public static final String EVAL_LABEL = "eval.label";
}
