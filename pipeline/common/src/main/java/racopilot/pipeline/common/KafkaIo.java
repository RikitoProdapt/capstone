package racopilot.pipeline.common;

import java.nio.charset.StandardCharsets;
import java.util.List;
import org.apache.flink.api.common.serialization.SerializationSchema;
import org.apache.flink.api.common.typeinfo.TypeInformation;
import org.apache.flink.connector.base.DeliveryGuarantee;
import org.apache.flink.connector.kafka.sink.KafkaRecordSerializationSchema;
import org.apache.flink.connector.kafka.sink.KafkaSink;
import org.apache.flink.connector.kafka.source.KafkaSource;
import org.apache.flink.connector.kafka.source.enumerator.initializer.OffsetsInitializer;
import org.apache.flink.connector.kafka.source.reader.deserializer.KafkaRecordDeserializationSchema;
import org.apache.flink.util.Collector;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.OffsetResetStrategy;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.header.Header;

/**
 * Kafka の読み書き。
 * 読む側: オフセットは Flink のチェックポイントに入り、チェックポイントの完了時に Kafka にも記録する。
 * 書く側: トランザクション(exactly-once)。チェックポイントが完了したときに確定する。
 */
public final class KafkaIo {
    private KafkaIo() {}

    /** 状態なしで始めるとき、前回のグループの位置から読む(位置が無ければ先頭から)。 */
    public static OffsetsInitializer committed() {
        return OffsetsInitializer.committedOffsets(OffsetResetStrategy.EARLIEST);
    }

    public static KafkaSource<KafkaMsg> source(JobSettings s, String groupId, List<String> topics, boolean readCommitted) {
        return source(s, groupId, topics, readCommitted, committed());
    }

    /**
     * start は「状態なしで始めるとき」の読み始めの位置。チェックポイントやセーブポイントから再開するときは、
     * そこに入っている位置が使われ、start は使われない。
     */
    public static KafkaSource<KafkaMsg> source(JobSettings s, String groupId, List<String> topics, boolean readCommitted,
            OffsetsInitializer start) {
        return KafkaSource.<KafkaMsg>builder()
                .setBootstrapServers(s.kafkaBootstrap)
                .setTopics(topics)
                .setGroupId(groupId)
                .setStartingOffsets(start)
                .setDeserializer(new MsgDeserializer())
                .setProperty("isolation.level", readCommitted ? "read_committed" : "read_uncommitted")
                .setProperty("commit.offsets.on.checkpoint", "true")
                .build();
    }

    public static KafkaSink<OutRecord> sink(JobSettings s, String transactionalIdPrefix) {
        return KafkaSink.<OutRecord>builder()
                .setBootstrapServers(s.kafkaBootstrap)
                .setRecordSerializer(new OutSerializer())
                .setDeliveryGuarantee(DeliveryGuarantee.EXACTLY_ONCE)
                .setTransactionalIdPrefix(transactionalIdPrefix)
                .setProperty("transaction.timeout.ms", Long.toString(s.transactionTimeoutMs))
                .setProperty("enable.idempotence", "true")
                .setProperty("acks", "all")
                .build();
    }

    /** キー、値、ヘッダ line_no、位置を取り出す。 */
    public static class MsgDeserializer implements KafkaRecordDeserializationSchema<KafkaMsg> {
        private static final long serialVersionUID = 1L;

        @Override
        public void deserialize(ConsumerRecord<byte[], byte[]> record, Collector<KafkaMsg> out) {
            KafkaMsg m = new KafkaMsg();
            m.topic = record.topic();
            m.partition = record.partition();
            m.offset = record.offset();
            m.key = record.key() == null ? null : new String(record.key(), StandardCharsets.UTF_8);
            m.value = record.value() == null ? null : new String(record.value(), StandardCharsets.UTF_8);
            Header h = record.headers().lastHeader("line_no");
            m.lineNo = h == null ? null : parseLineNo(h.value());
            m.landedMs = record.timestamp() >= 0 ? record.timestamp() : -1;
            out.collect(m);
        }

        @Override
        public TypeInformation<KafkaMsg> getProducedType() {
            return TypeInformation.of(KafkaMsg.class);
        }
    }

    /** line_no は10進の文字列を想定する。4バイトか8バイトの2進数でも読む。 */
    public static Long parseLineNo(byte[] raw) {
        if (raw == null || raw.length == 0) {
            return null;
        }
        boolean digits = raw.length <= 18;
        for (byte b : raw) {
            digits &= b >= '0' && b <= '9';
        }
        if (digits) {
            return Long.parseLong(new String(raw, StandardCharsets.US_ASCII));
        }
        if (raw.length == 4 || raw.length == 8) {
            long v = 0;
            for (byte b : raw) {
                v = (v << 8) | (b & 0xFF);
            }
            return v >= 0 ? v : null;
        }
        return null;
    }

    public static class OutSerializer implements KafkaRecordSerializationSchema<OutRecord> {
        private static final long serialVersionUID = 1L;

        @Override
        public void open(SerializationSchema.InitializationContext context, KafkaSinkContext sinkContext) {}

        @Override
        public ProducerRecord<byte[], byte[]> serialize(OutRecord r, KafkaSinkContext context, Long timestamp) {
            byte[] key = r.key == null ? null : r.key.getBytes(StandardCharsets.UTF_8);
            return new ProducerRecord<>(r.topic, key, r.value.getBytes(StandardCharsets.UTF_8));
        }
    }
}
