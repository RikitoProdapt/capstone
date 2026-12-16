package racopilot.pipeline.checks;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 検査の中で流れる型と、状態に置く型。どれもマスク済みの値だけを持つ。
 * Flink が POJO として扱える形(public な項目と引数なしのコンストラクタ)にしてある。
 */
public final class Model {
    private Model() {}

    /** ra.usage の1件。 */
    public static class Usage {
        public String recordId;
        public String subToken;
        public String circle;
        public String service;
        public String ratingGroup;
        public String startTime;
        public long startMs;
        public BigDecimal quantity;
        public String cellCluster;
        public String tariffId;
        /** null は未課金。 */
        public BigDecimal ratedAmount;
        public String partnerId;
        public String neToken;
        public String sourceFile;
        /** null 可。 */
        public Long fileSeq;
        /** null 可。 */
        public Long lineNo;
        /** 届いた時刻。状態に置くときにだけ入れる。 */
        public long arrivedMs;

        public Usage() {}
    }

    /** ra.recharge の1件。 */
    public static class Recharge {
        public String rechargeId;
        public String subToken;
        public String circle;
        public String channel;
        public BigDecimal amount;
        public BigDecimal balanceBefore;
        public BigDecimal balanceAfter;
        public String ts;
        public long tsMs;

        public Recharge() {}
    }

    /** 加入者ごとの検査に入る1件。利用かチャージのどちらか。 */
    public static class SubEvent {
        public Usage usage;
        public Recharge recharge;
        /** 料金表の新しい版のために流し直した利用(ra.rerate)。料金の判定だけをし直す。 */
        public boolean rerate;
        /** 取り込みが退けた行の課金(record_id・加入者・時刻・課金額だけ)。残高の台帳にだけ入れる。 */
        public boolean unreadable;

        public SubEvent() {}

        public static SubEvent rerateOf(Usage u) {
            SubEvent e = of(u);
            e.rerate = true;
            return e;
        }

        public static SubEvent of(Usage u) {
            SubEvent e = new SubEvent();
            e.usage = u;
            return e;
        }

        /**
         * 退けた行から加入者・時刻・課金額が拾えたなら、その課金を残高の台帳に入れる。事業者の課金システムは退けた行も課金して
         * いるので、入れないと残高が合わないように見える。拾えなければ null。
         */
        public static SubEvent unreadableOf(Reject r) {
            if (r.subToken == null || r.recordId == null || r.eventMs == null || r.ratedAmount == null) {
                return null;
            }
            Usage u = new Usage();
            u.recordId = r.recordId;
            u.subToken = r.subToken;
            u.startMs = r.eventMs;
            u.ratedAmount = r.ratedAmount;
            SubEvent e = of(u);
            e.unreadable = true;
            return e;
        }

        public static SubEvent of(Recharge r) {
            SubEvent e = new SubEvent();
            e.recharge = r;
            return e;
        }

        public String subToken() {
            return usage != null ? usage.subToken : recharge.subToken;
        }
    }

    /** ra.file の1件。 */
    public static class FileEvent {
        public String sourceFile;
        public String stream;
        public String neToken;
        public String partnerId;
        public Long fileSeq;
        public String kind;
        public Long declaredCount;
        public Long arrivedCount;
        public long arrivedMs;

        public FileEvent() {}

        /** 連番を追う単位。同じ装置(または相手)の同じ流れ。 */
        public String origin() {
            return stream + "|" + (neToken != null ? neToken : partnerId != null ? partnerId : "-");
        }
    }

    /** ra.log のうち検査に使う分(FILE_CLOSE)。 */
    public static class LogEvent {
        public String neToken;
        public long tsMs;
        public String event;
        public String file;
        public Long recordsIn;
        public Long recordsOut;

        public LogEvent() {}
    }

    /** ra.settlement の1行。 */
    public static class SettlementLine {
        public String partnerId;
        public String usageDate;
        public String service;
        public String ratingGroup;
        public long recordCount;
        public BigDecimal settledAmount;
        public String sourceFile;
        /** null 可(古い形の記録)。 */
        public Long lineNo;
        public long arrivedMs;

        public SettlementLine() {}
    }

    /** 精算の突き合わせに入る1件。こちらの利用か、相手の精算行。 */
    public static class SettleEvent {
        public Usage usage;
        public SettlementLine line;
        /** こちらが退けた相手先の記録(取り込みで読めなかった行)。 */
        public Reject rejected;
        /** 精算ファイルを読み終えたマーカー。相手と日(YYYY-MM-DD)。 */
        public String closedPartner;
        public String closedDate;
        public String closedFile;

        public SettleEvent() {}

        private static final java.util.regex.Pattern FILE_DATE =
                java.util.regex.Pattern.compile("_(\\d{4})(\\d{2})(\\d{2})\\.[A-Za-z0-9]+$");

        /**
         * 精算ファイルの末尾行なら、読み終えたマーカーにする。日はファイル名 STL_<partner>_<YYYYMMDD>.csv から取る
         * (ra.file に利用日の欄が無いため)。精算のファイルでない、名前から日が取れない、のときは null。
         */
        public static SettleEvent closeOf(FileEvent f) {
            if (!"settlement".equals(f.stream) || !"TRAILER".equals(f.kind) || f.partnerId == null
                    || f.sourceFile == null) {
                return null;
            }
            java.util.regex.Matcher m = FILE_DATE.matcher(f.sourceFile);
            if (!m.find()) {
                return null;
            }
            SettleEvent e = new SettleEvent();
            e.closedPartner = f.partnerId;
            e.closedDate = m.group(1) + "-" + m.group(2) + "-" + m.group(3);
            e.closedFile = f.sourceFile;
            return e;
        }

        public static SettleEvent of(Usage u) {
            SettleEvent e = new SettleEvent();
            e.usage = u;
            return e;
        }

        public static SettleEvent of(SettlementLine l) {
            SettleEvent e = new SettleEvent();
            e.line = l;
            return e;
        }

        /** 相手先の欄が拾えた退けた行なら、精算の突き合わせに入れる。そうでなければ null。 */
        public static SettleEvent rejectedOf(Reject r) {
            if (r.partnerId == null || r.usageDate == null || r.service == null || r.ratingGroup == null) {
                return null;
            }
            SettleEvent e = new SettleEvent();
            e.rejected = r;
            return e;
        }

        /** 突き合わせの単位: 相手・日。 */
        public String key() {
            if (closedPartner != null) {
                return closedPartner + "|" + closedDate;
            }
            if (line != null) {
                return line.partnerId + "|" + line.usageDate;
            }
            if (rejected != null) {
                return rejected.partnerId + "|" + rejected.usageDate;
            }
            return usage.partnerId + "|" + usage.startTime.substring(0, 10);
        }

        /** その中の1行: サービス・rating_group。 */
        public String group() {
            if (line != null) {
                return line.service + "|" + line.ratingGroup;
            }
            if (rejected != null) {
                return rejected.service + "|" + rejected.ratingGroup;
            }
            return usage.service + "|" + usage.ratingGroup;
        }
    }

    /** ra.reject の1件。 */
    public static class Reject {
        public String source;
        public String sourceFile;
        public Long lineNo;
        public String reason;
        public long arrivedMs;
        /** ファイルを出した装置(トークン)。無ければ null。 */
        public String neToken;
        /** 取り込みが退けた行から拾えた欄(無ければ null)。残高と精算の突き合わせに使う。 */
        public String recordId;
        public String subToken;
        public Long eventMs;
        public String partnerId;
        public String usageDate;
        public String service;
        public String ratingGroup;
        public BigDecimal ratedAmount;

        public Reject() {}
    }

    /** 料金表の1行。 */
    public static class Rate {
        public String service;
        public String ratingGroup;
        public BigDecimal unitSize;
        public BigDecimal pricePerUnit;

        public Rate() {}
    }

    /** ra.tariff の1件(タリフの1つの版)。検査に使う項目だけ。 */
    public static class TariffVersion {
        public String tariffId;
        public String docVersion;
        public long effectiveFromMs;
        public List<Rate> rates = new ArrayList<>();
        public List<String> zeroRatedGroups = new ArrayList<>();

        public TariffVersion() {}
    }

    /** 1つのタリフの版の並び。effective_from の古い順。 */
    public static class TariffTable {
        public List<TariffVersion> versions = new ArrayList<>();

        public TariffTable() {}

        /** 同じ版が来たら置き換える。 */
        public void put(TariffVersion v) {
            versions.removeIf(x -> x.docVersion.equals(v.docVersion));
            versions.add(v);
            versions.sort((a, b) -> a.effectiveFromMs != b.effectiveFromMs
                    ? Long.compare(a.effectiveFromMs, b.effectiveFromMs)
                    : a.docVersion.compareTo(b.docVersion));
        }

        /** その時刻に有効な版。無ければ null。 */
        public TariffVersion effectiveAt(long timeMs) {
            TariffVersion hit = null;
            for (TariffVersion v : versions) {
                if (v.effectiveFromMs <= timeMs) {
                    hit = v;
                }
            }
            return hit;
        }
    }

    /** 検査の結果1件(ra.finding)。 */
    public static class Finding {
        public String findingId;
        public String control;
        public String refType;
        public String refId;
        public String subToken;
        // dims
        public String service;
        public String ratingGroup;
        public String tariffId;
        public String neToken;
        public String circle;
        public String cellCluster;
        public String partnerId;
        public String sourceFile;
        /** アラームをまとめる軸にだけ使う(チャージの経路、ファイルの流れ)。finding の dims には出さない。 */
        public String channel;
        public String stream;
        public long eventMs;
        public BigDecimal expected;
        public BigDecimal actual;
        public BigDecimal delta;
        public Map<String, String> detail = new HashMap<>();
        public long detectedMs;

        public Finding() {}
    }

    /**
     * finding と、アラームへの足し込み方。
     * countDelta: +1 新規、0 同じ finding の訂正、-1 解消。prevDelta: 前に足し込んだ金額(訂正・解消のとき引く)。
     */
    public static class FindingUpdate {
        public Finding finding;
        public int countDelta;
        public BigDecimal prevDelta;
        public String alarmId;

        public FindingUpdate() {}
    }
}
