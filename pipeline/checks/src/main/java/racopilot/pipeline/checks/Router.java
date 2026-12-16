package racopilot.pipeline.checks;

import org.apache.flink.api.common.typeinfo.TypeInformation;
import org.apache.flink.streaming.api.functions.ProcessFunction;
import org.apache.flink.util.Collector;
import org.apache.flink.util.OutputTag;
import racopilot.pipeline.checks.Model.FileEvent;
import racopilot.pipeline.checks.Model.Finding;
import racopilot.pipeline.checks.Model.FindingUpdate;
import racopilot.pipeline.checks.Model.LogEvent;
import racopilot.pipeline.checks.Model.Recharge;
import racopilot.pipeline.checks.Model.Reject;
import racopilot.pipeline.checks.Model.SettleEvent;
import racopilot.pipeline.checks.Model.SettlementLine;
import racopilot.pipeline.checks.Model.SubEvent;
import racopilot.pipeline.checks.Model.TariffVersion;
import racopilot.pipeline.checks.Model.Usage;
import racopilot.pipeline.common.Clock;
import racopilot.pipeline.common.KafkaMsg;
import racopilot.pipeline.common.Topics;

/**
 * ra.* の JSON を型に読み、検査ごとの流れに分ける。
 * 本流は加入者ごとの検査に入るもの(利用、チャージ)。ほかは側流。
 * 読めない記録は黙って捨てず、PARSE_REJECT の finding にする(位置だけを載せる)。
 */
public class Router extends ProcessFunction<KafkaMsg, SubEvent> {
    private static final long serialVersionUID = 1L;

    public static final OutputTag<FileEvent> FILES = new OutputTag<>("files", TypeInformation.of(FileEvent.class));
    public static final OutputTag<LogEvent> LOGS = new OutputTag<>("logs", TypeInformation.of(LogEvent.class));
    public static final OutputTag<SettlementLine> SETTLEMENTS =
            new OutputTag<>("settlements", TypeInformation.of(SettlementLine.class));
    /** 精算の突き合わせに入る、精算行と利用のほかの出来事: 精算ファイルの末尾行(読み終えたマーカー)と、こちらが退けた相手先の記録。 */
    public static final OutputTag<SettleEvent> SETTLEMENT_EVENTS =
            new OutputTag<>("settlement-events", TypeInformation.of(SettleEvent.class));
    public static final OutputTag<Reject> REJECTS = new OutputTag<>("rejects", TypeInformation.of(Reject.class));
    public static final OutputTag<TariffVersion> TARIFFS =
            new OutputTag<>("tariffs", TypeInformation.of(TariffVersion.class));
    public static final OutputTag<FindingUpdate> UNREADABLE =
            new OutputTag<>("unreadable", TypeInformation.of(FindingUpdate.class));

    private final Clock clock;

    public Router(Clock clock) {
        this.clock = clock;
    }

    @Override
    public void processElement(KafkaMsg m, Context ctx, Collector<SubEvent> out) {
        if (m.topic == null) {
            return;
        }
        boolean ok = true;
        switch (m.topic) {
            case Topics.RA_USAGE: {
                Usage u = Records.usage(m.value);
                if (ok = u != null) {
                    out.collect(SubEvent.of(u));
                }
                break;
            }
            case Topics.RA_RERATE: {
                Usage u = Records.usage(m.value);
                if (ok = u != null) {
                    out.collect(SubEvent.rerateOf(u));
                }
                break;
            }
            case Topics.RA_RECHARGE: {
                Recharge r = Records.recharge(m.value);
                if (ok = r != null) {
                    out.collect(SubEvent.of(r));
                }
                break;
            }
            case Topics.RA_FILE: {
                FileEvent f = Records.file(m.value);
                if (ok = f != null) {
                    ctx.output(FILES, f);
                    SettleEvent close = SettleEvent.closeOf(f);
                    if (close != null) {
                        ctx.output(SETTLEMENT_EVENTS, close);
                    }
                }
                break;
            }
            case Topics.RA_LOG: {
                LogEvent l = Records.log(m.value);
                if ((ok = l != null) && l != Records.SKIP) {
                    ctx.output(LOGS, l);
                }
                break;
            }
            case Topics.RA_SETTLEMENT: {
                SettlementLine s = Records.settlement(m.value);
                if (ok = s != null) {
                    ctx.output(SETTLEMENTS, s);
                }
                break;
            }
            case Topics.RA_REJECT: {
                Reject r = Records.reject(m.value);
                if (ok = r != null) {
                    ctx.output(REJECTS, r);
                    SubEvent unreadable = SubEvent.unreadableOf(r);
                    if (unreadable != null) {
                        out.collect(unreadable);
                    }
                    SettleEvent rejectedPartnerRecord = SettleEvent.rejectedOf(r);
                    if (rejectedPartnerRecord != null) {
                        ctx.output(SETTLEMENT_EVENTS, rejectedPartnerRecord);
                    }
                }
                break;
            }
            case Topics.RA_TARIFF: {
                if (m.value == null) {
                    break; // 圧縮トピックの削除マーカー
                }
                TariffVersion t = Records.tariff(m.value);
                if (ok = t != null) {
                    ctx.output(TARIFFS, t);
                }
                break;
            }
            default:
                break;
        }
        if (!ok) {
            // 出来事の時刻は、その記録が届いた時刻(Kafka が付けた時刻)。処理した時刻で alarm_id が変わらないようにする。
            long now = clock.nowMs();
            Long arrived = ctx.timestamp();
            Finding f = Findings.create(Findings.PARSE_REJECT, refType(m.topic), m.position(),
                    arrived != null ? arrived : now, now);
            f.stream = m.topic;
            f.detail.put("source", m.topic);
            f.detail.put("reason", "MALFORMED_RA_RECORD");
            ctx.output(UNREADABLE, Findings.opened(f));
        }
    }

    private static String refType(String topic) {
        switch (topic) {
            case Topics.RA_RECHARGE:
                return "recharge";
            case Topics.RA_FILE:
            case Topics.RA_TARIFF:
                return "file";
            case Topics.RA_LOG:
                return "log";
            case Topics.RA_SETTLEMENT:
                return "settlement";
            default:
                return "usage";
        }
    }
}
