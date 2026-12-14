package racopilot.pipeline.common;

/** Kafka に書く1件。トピック、キー、JSON の値。 */
public class OutRecord {
    public String topic;
    public String key;
    public String value;

    public OutRecord() {}

    public OutRecord(String topic, String key, String value) {
        this.topic = topic;
        this.key = key;
        this.value = value;
    }

    @Override
    public String toString() {
        return "OutRecord[" + topic + "]";
    }
}
