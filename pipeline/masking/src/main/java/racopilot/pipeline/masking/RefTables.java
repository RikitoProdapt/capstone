package racopilot.pipeline.masking;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * 参照表。number_series.csv(prefix4,circle)と cells.csv(cell_id,lat,lon,cell_cluster,circle)。
 * network_elements.csv(ne_host,ip,…)があれば、ホスト名と IP も読む(自由文の中の平文を見つけるため)。
 * 緯度経度は読み捨てる(clear zone の外に出さない)。
 */
public final class RefTables {
    public static final String UNKNOWN_CIRCLE = "CIRCLE00";
    public static final String UNKNOWN_CLUSTER = "C-000";

    private final Map<String, String> circleByPrefix;
    private final Map<String, String> clusterByCell;
    private final Set<String> hosts;
    private final Pattern cellShape;

    /** 参照表が無いときにも使うセル ID の形(取り決めの例 MH-MUM-04512)。 */
    static final String DEFAULT_CELL_SHAPE = "[A-Z]{2,}-[A-Z]{3,}-[0-9]{5,}";

    public RefTables(Map<String, String> circleByPrefix, Map<String, String> clusterByCell) {
        this(circleByPrefix, clusterByCell, Set.of());
    }

    public RefTables(Map<String, String> circleByPrefix, Map<String, String> clusterByCell, Set<String> hosts) {
        this.circleByPrefix = Map.copyOf(circleByPrefix);
        this.clusterByCell = Map.copyOf(clusterByCell);
        Set<String> lower = new HashSet<>();
        for (String h : hosts) {
            lower.add(h.toLowerCase(Locale.ROOT));
        }
        this.hosts = Set.copyOf(lower);
        this.cellShape = Pattern.compile("(?<![A-Za-z0-9])(?:" + String.join("|", shapesOf(clusterByCell.keySet()))
                + ")(?![A-Za-z0-9])");
    }

    /**
     * セル ID の形を、参照表にある ID から作る。英大文字の並びと数字の並びは「その長さ以上」、ほかの文字はそのまま。
     * 例: MH-MUM-04512 → [A-Z]{2,}-[A-Z]{3,}-[0-9]{5,}。表に無いセル(ローミング先など)も同じ形なら拾える。
     */
    static Set<String> shapesOf(Iterable<String> cellIds) {
        Set<String> shapes = new TreeSet<>();
        shapes.add(DEFAULT_CELL_SHAPE);
        for (String id : cellIds) {
            StringBuilder sb = new StringBuilder();
            int i = 0;
            boolean usable = id.length() >= 6;
            while (i < id.length()) {
                char c = id.charAt(i);
                int j = i;
                if (c >= 'A' && c <= 'Z') {
                    while (j < id.length() && id.charAt(j) >= 'A' && id.charAt(j) <= 'Z') {
                        j++;
                    }
                    sb.append("[A-Z]{").append(j - i).append(",}");
                } else if (c >= '0' && c <= '9') {
                    while (j < id.length() && id.charAt(j) >= '0' && id.charAt(j) <= '9') {
                        j++;
                    }
                    sb.append("[0-9]{").append(j - i).append(",}");
                } else if (c == '-' || c == '_' || c == '.' || c == ':' || c == '/') {
                    j++;
                    sb.append(Pattern.quote(String.valueOf(c)));
                } else {
                    usable = false;
                    break;
                }
                i = j;
            }
            // 区切りの無い形(英字だけ、数字だけ)は広すぎるので使わない
            if (usable && sb.indexOf("\\Q") >= 0) {
                shapes.add(sb.toString());
            }
        }
        return shapes;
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
        Set<String> hosts = new HashSet<>();
        Path elementsFile = refDir.resolve("network_elements.csv");
        if (Files.isRegularFile(elementsFile)) {
            for (String[] f : rows(elementsFile)) {
                if (f.length >= 1 && !f[0].equalsIgnoreCase("ne_host") && !f[0].isEmpty()) {
                    hosts.add(f[0]);
                }
            }
        }
        return new RefTables(series, cells, hosts);
    }

    /** 参照表にあるホスト名か(小文字で比べる)。 */
    public boolean isKnownHost(String lowerCaseName) {
        return hosts.contains(lowerCaseName);
    }

    /** 文中のセル ID を見つけるための形。 */
    public Pattern cellShape() {
        return cellShape;
    }

    public boolean isKnownCell(String cellId) {
        return clusterByCell.containsKey(cellId);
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
