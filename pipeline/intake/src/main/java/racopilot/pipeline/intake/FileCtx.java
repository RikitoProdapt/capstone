package racopilot.pipeline.intake;

/** 読みかけのファイルの文脈。先頭行で作り、末尾行で消す。持つのはマスク済みの値だけ。 */
public class FileCtx {
    public String sourceFile;
    public String neToken;
    public String partnerId;
    public Long fileSeq;
    /** 届いたデータ行の数(解釈できなかった行も数える)。 */
    public long arrived;
    public boolean headerSeen;
    /** 先頭行の created_utc。無ければ null。 */
    public Long createdMs;

    public FileCtx() {}
}
