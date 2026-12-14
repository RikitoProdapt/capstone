package racopilot.pipeline.intake;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import racopilot.pipeline.masking.Masker;
import racopilot.pipeline.masking.RefTables;

/** テストで使う行の組み立てと、試験用の鍵・参照表。 */
final class TestData {
    private TestData() {}

    static final String KEY = "test-key-not-for-production";
    static final String HOST = "med-gw-01.blr.opnet.example";
    static final String CSV_FILE = "USG_med-gw-01_20261211_000123.csv";
    static final String FW_FILE = "USG_med-gw-02_20261211_000007.dat";

    static Masker masker() {
        return new Masker(KEY.getBytes(), new RefTables(Map.of("9820", "CIRCLE07"), Map.of("MH-MUM-04512", "C-118")));
    }

    /** 鍵ファイルと参照表を dir に書き、設定を返す。 */
    static IntakeSettings settings(Path dir) throws IOException {
        Files.writeString(dir.resolve("mask.key"), KEY + "\n");
        Files.writeString(dir.resolve("number_series.csv"), "prefix4,circle\n9820,CIRCLE07\n");
        Files.writeString(dir.resolve("cells.csv"),
                "cell_id,lat,lon,cell_cluster,circle\nMH-MUM-04512,19.0760,72.8777,C-118,CIRCLE07\n");
        IntakeSettings s = new IntakeSettings();
        s.maskKeyFile = dir.resolve("mask.key").toString();
        s.refDir = dir.toString();
        return s;
    }

    static String csv(String recordId, String msisdn, String rated, String gt) {
        return String.join(",", recordId, msisdn, "404200123456789", "352099001761481", "data",
                "2026-12-11T10:00:00Z", "2048", "MH-MUM-04512", "T100", rated, "default", "", gt);
    }

    static String csvHeader(String file, long seq) {
        return "#HDR," + file + "," + HOST + "," + seq + ",2026-12-11T10:05:00Z";
    }

    static String fwHeader(String file, String host, long seq) {
        return "H" + left(file, 40) + left(host, 40) + right(Long.toString(seq), 6) + left("2026-12-11T10:05:00Z", 20);
    }

    static String fwTrailer(String file, long count) {
        return "T" + left(file, 40) + right(Long.toString(count), 8);
    }

    static String fw(String recordId, String msisdn, String service, String quantity, String rated, String group,
            String partner, String gt) {
        return "D" + left(recordId, 20) + left(msisdn, 13) + left("404200123456789", 15) + left("352099001761481", 15)
                + left(service, 7) + left("2026-12-11T10:00:00Z", 20) + right(quantity, 12) + left("MH-MUM-04512", 14)
                + left("T100", 8) + right(rated, 10) + left(group, 12) + left(partner, 8) + left(gt, 8);
    }

    static String left(String s, int w) {
        return String.format("%-" + w + "s", s);
    }

    static String right(String s, int w) {
        return String.format("%" + w + "s", s);
    }

    /** メモリ上のファイル文脈。 */
    static final class MemStore implements FileCtxStore {
        FileCtx ctx;

        @Override
        public FileCtx get() {
            return ctx;
        }

        @Override
        public void put(FileCtx c) {
            ctx = c;
        }

        @Override
        public void clear() {
            ctx = null;
        }
    }
}
