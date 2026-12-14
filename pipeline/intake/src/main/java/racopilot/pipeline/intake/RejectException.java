package racopilot.pipeline.intake;

/**
 * 行を解釈できなかったことを表す。持つのは理由のコードだけで、行の中身は持たない。
 * スタックトレースも作らない(入力の値が紛れ込む経路を作らない)。
 */
public final class RejectException extends Exception {
    private static final long serialVersionUID = 1L;
    private final String reason;

    public RejectException(String reason) {
        super(reason, null, false, false);
        this.reason = reason;
    }

    public String reason() {
        return reason;
    }
}
