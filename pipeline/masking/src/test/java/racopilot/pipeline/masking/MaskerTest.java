package racopilot.pipeline.masking;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** docs/reference/contracts.md 3章のテストベクタ。Python 側と同じ値になること。 */
class MaskerTest {
    static final byte[] KEY = "test-key-not-for-production".getBytes(StandardCharsets.UTF_8);

    final Masker m = new Masker(KEY, new RefTables(Map.of("9820", "CIRCLE07"), Map.of("MH-MUM-04512", "C-118")));

    @Test
    void contractVectors() {
        assertEquals("I4LO4P5GFFQE", m.h("msisdn", "9820012345"));
        assertEquals("98XX-CIRCLE07-SUB_I4LO4P5GFFQE", m.msisdn("+91 98200 12345", "CIRCLE07"));
        assertEquals("98XX-CIRCLE07-SUB_I4LO4P5GFFQE", m.msisdn("+91 98200 12345"));
        assertEquals("IMSI_RPLK5R3BBULH", m.imsi("404200123456789"));
        assertEquals("CELL_7JQENLK6T53B", m.cell("MH-MUM-04512"));
        assertEquals("NE_ORGYTPFI2TTR", m.host("med-gw-01.blr.opnet.example"));
        assertEquals("NET_2BDR2ZW4.XAY2", m.ipv4("10.12.3.4"));
        assertEquals("NET_2BDR2ZW4.4NMI", m.ipv4("10.12.3.99"));
    }

    @Test
    void msisdnNormalisation() {
        assertEquals("9820012345", Masker.normaliseMsisdn("9820012345"));
        assertEquals("9820012345", Masker.normaliseMsisdn("09820012345"));
        assertEquals("9820012345", Masker.normaliseMsisdn("919820012345"));
        assertEquals("9820012345", Masker.normaliseMsisdn("+91-98200-12345"));
        assertNull(Masker.normaliseMsisdn("12345"));
        assertNull(Masker.normaliseMsisdn("98200123456789"));
        assertNull(Masker.normaliseMsisdn(null));
        assertNull(m.msisdn("abc"));
    }

    @Test
    void sameSubnetSharesPrefixAndHostIsCaseInsensitive() {
        assertEquals(m.ipv4("10.12.3.4").substring(0, 12), m.ipv4("10.12.3.99").substring(0, 12));
        assertFalse(m.ipv4("10.12.4.4").startsWith(m.ipv4("10.12.3.4").substring(0, 12)));
        assertEquals(m.host("MED-GW-01.BLR.opnet.example"), m.host("med-gw-01.blr.opnet.example"));
    }

    @Test
    void unknownReferenceFallsBack() {
        assertEquals("70XX-CIRCLE00-SUB_" + m.h("msisdn", "7012345678"), m.msisdn("7012345678"));
        assertEquals("C-118", m.cellCluster("MH-MUM-04512"));
        assertEquals("C-000", m.cellCluster("XX-NONE-1"));
        assertTrue(m.imei("35-209900-176148-1").startsWith("IMEI_"));
        assertTrue(m.account("AC-0001").startsWith("ACC_"));
    }

    @Test
    void refTablesAndKeyFromFiles(@TempDir Path dir) throws IOException {
        Files.writeString(dir.resolve("number_series.csv"), "prefix4,circle\n9820,CIRCLE07\n9911,CIRCLE02\n");
        Files.writeString(dir.resolve("cells.csv"), "cell_id,lat,lon,cell_cluster,circle\nMH-MUM-04512,19.07,72.87,C-118,CIRCLE07\n");
        RefTables ref = RefTables.load(dir);
        assertEquals("CIRCLE07", ref.circleOf("9820012345"));
        assertEquals("CIRCLE00", ref.circleOf("7000000000"));
        assertEquals("C-118", ref.clusterOf("MH-MUM-04512"));

        Path keyFile = dir.resolve("mask.key");
        Files.writeString(keyFile, "test-key-not-for-production\r\n");
        Masker fromFile = new Masker(Masker.readKey(keyFile), ref);
        assertEquals("I4LO4P5GFFQE", fromFile.h("msisdn", "9820012345"));

        Files.writeString(keyFile, "short\n");
        IOException e = assertThrows(IOException.class, () -> Masker.readKey(keyFile));
        assertFalse(e.getMessage().contains("short"));
    }
}
