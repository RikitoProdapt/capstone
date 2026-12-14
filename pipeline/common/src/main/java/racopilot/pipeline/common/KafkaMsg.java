package racopilot.pipeline.common;

/**
 * Kafka から読んだ1件。intake では value が平文なので、toString は中身を出さない。
 */
public class KafkaMsg {
    public String topic;
    public String key;
    public String value;
    /** ヘッダ line_no(1始まり)。無ければ null。 */
    public Long lineNo;
    public int partition;
    public long offset;
    /**
     * 事業者側で記録が着地した時刻(Kafka の記録の時刻、ミリ秒)。無ければ -1。
     * 届いた時刻(arrived_at)はこれを使う。処理した時刻を使うと、こちらの遅れ(停止からの再開、流し直し)が
     * 事業者側の届き方に混ざり、程度側が「ふだんの届き方」と比べられなくなる。
     */
    public long landedMs = -1;

    public KafkaMsg() {}

    public KafkaMsg(String topic, String key, String value, Long lineNo) {
        this.topic = topic;
        this.key = key;
        this.value = value;
        this.lineNo = lineNo;
    }

    public KafkaMsg at(int partition, long offset) {
        this.partition = partition;
        this.offset = offset;
        return this;
    }

    /** 位置だけを言う。キーと値は出さない。 */
    public String position() {
        return topic + ":" + partition + ":" + offset;
    }

    @Override
    public String toString() {
        return "KafkaMsg[" + position() + "]";
    }
}
