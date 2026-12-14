package racopilot.pipeline.intake;

/** ファイルの文脈の置き場。Flink ではキーごとの状態、単体テストではメモリ。 */
public interface FileCtxStore {
    FileCtx get() throws Exception;

    void put(FileCtx ctx) throws Exception;

    void clear() throws Exception;

    /** 状態を持たない入力(チャージ、ログ)用。 */
    FileCtxStore NONE = new FileCtxStore() {
        @Override
        public FileCtx get() {
            return null;
        }

        @Override
        public void put(FileCtx ctx) {}

        @Override
        public void clear() {}
    };
}
