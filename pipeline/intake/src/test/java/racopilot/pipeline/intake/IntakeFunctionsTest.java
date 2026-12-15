package racopilot.pipeline.intake;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class IntakeFunctionsTest {

    private static IntakeSettings settings(Path dir) throws IOException {
        Files.writeString(dir.resolve("mask.key"), "test-key-not-for-production\n");
        Path ref = Files.createDirectories(dir.resolve("ref"));
        IntakeSettings s = new IntakeSettings();
        s.maskKeyFile = dir.resolve("mask.key").toString();
        s.refDir = ref.toString();
        return s;
    }

    /** 参照表が無いまま始めると、全員が地域「不明」のトークンになり、台帳や保管庫と食い違う。だから始めない。 */
    @Test
    void refusesToStartWithoutReferenceTables(@TempDir Path dir) throws IOException {
        IntakeSettings s = settings(dir);
        IOException e = assertThrows(IOException.class, () -> IntakeFunctions.load(s));
        assertTrue(e.getMessage().contains("参照表が無い"));

        Files.writeString(Path.of(s.refDir, "number_series.csv"), "prefix4,circle\n9820,CIRCLE07\n");
        assertThrows(IOException.class, () -> IntakeFunctions.load(s));        // セルの表もまだ無い
    }

    @Test
    void startsOnceReferenceTablesArePlaced(@TempDir Path dir) throws IOException {
        IntakeSettings s = settings(dir);
        Files.writeString(Path.of(s.refDir, "number_series.csv"), "prefix4,circle\n9820,CIRCLE07\n");
        Files.writeString(Path.of(s.refDir, "cells.csv"),
                "cell_id,lat,lon,cell_cluster,circle\nMH-MUM-04512,19.07,72.87,C-118,CIRCLE07\n");
        assertNotNull(IntakeFunctions.load(s));
    }
}
