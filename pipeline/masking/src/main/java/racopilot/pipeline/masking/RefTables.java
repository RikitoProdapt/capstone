package racopilot.pipeline.masking;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 参照表。number_series.csv(prefix4,circle)と cells.csv(cell_id,lat,lon,cell_cluster,circle)。
 * 緯度経度は読み捨てる(clear zone の外に出さない)。
 */
public final class RefTables {
    public static final String UNKNOWN_CIRCLE = "CIRCLE00";
    public static final String UNKNOWN_CLUSTER = "C-000";

    private final Map<String, String> circleByPrefix;
    private final Map<String, String> clusterByCell;

    public RefTables(Map<String, String> circleByPrefix, Map<String, String> clusterByCell) {
        this.circleByPrefix = Map.copyOf(circleByPrefix);
        this.clusterByCell = Map.copyOf(clusterByCell);
    }

    public static RefTables empty() {
        return new RefTables(Map.of(), Map.of());
    }

    /** 参照表を読む。ファイルが無ければ空の表(すべて CIRCLE00 / C-000)にする。 */
    public static RefTables load(Path refDir) throws IOException {
        Map<String, String> series = new HashMap<>();
        Map<String, String> cells = new HashMap<>();
        Path seriesFile = refDir.resolve("number_series.csv");
        if (Files.isRegularFile(seriesFile)) {
            for (String[] f : rows(seriesFile)) {
                if (f.length >= 2 && f[0].matches("\\d{4}")) {
                    series.put(f[0], f[1]);
                }
            }
        }
        Path cellsFile = refDir.resolve("cells.csv");
        if (Files.isRegularFile(cellsFile)) {
            for (String[] f : rows(cellsFile)) {
                if (f.length >= 4 && !f[0].equalsIgnoreCase("cell_id") && !f[0].isEmpty()) {
                    cells.put(f[0], f[3]);
                }
            }
        }
        return new RefTables(series, cells);
    }

    private static List<String[]> rows(Path file) throws IOException {
        return Files.readAllLines(file, StandardCharsets.UTF_8).stream()
                .map(l -> l.startsWith("﻿") ? l.substring(1) : l)
                .filter(l -> !l.isBlank())
                .map(l -> {
                    String[] f = l.split(",", -1);
                    for (int i = 0; i < f.length; i++) {
                        f[i] = f[i].trim();
                    }
                    return f;
                })
                .toList();
    }

    public String circleOf(String msisdn10) {
        return circleByPrefix.getOrDefault(msisdn10.substring(0, 4), UNKNOWN_CIRCLE);
    }

    public String clusterOf(String cellId) {
        return clusterByCell.getOrDefault(cellId, UNKNOWN_CLUSTER);
    }

    public int seriesSize() {
        return circleByPrefix.size();
    }

    public int cellsSize() {
        return clusterByCell.size();
    }
}
