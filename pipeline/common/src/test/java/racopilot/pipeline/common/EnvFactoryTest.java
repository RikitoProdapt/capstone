package racopilot.pipeline.common;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.FileTime;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** 載せ替えたときに、最新のチェックポイントから続ける(RESTORE_PATH=latest)。 */
class EnvFactoryTest {

    static Path checkpoint(Path root, String job, String jobId, int n, long modifiedMs, boolean finished)
            throws Exception {
        Path dir = Files.createDirectories(root.resolve(job).resolve(jobId).resolve("chk-" + n));
        if (finished) {
            Path meta = Files.writeString(dir.resolve("_metadata"), "x");
            Files.setLastModifiedTime(meta, FileTime.fromMillis(modifiedMs));
        }
        return dir;
    }

    static JobSettings settings(Path root, String restore) {
        JobSettings s = new JobSettings();
        s.checkpointDir = root.toUri().toString();
        s.restorePath = restore;
        return s;
    }

    @Test
    void latestPicksTheNewestFinishedCheckpointAcrossJobIds(@TempDir Path root) throws Exception {
        checkpoint(root, "ra-checks", "old-job", 1505, 1_000, true);
        Path newest = checkpoint(root, "ra-checks", "new-job", 3, 3_000, true);
        checkpoint(root, "ra-checks", "new-job", 2, 2_000, true);
        // 書きかけ(_metadata が無い)は選ばない
        checkpoint(root, "ra-checks", "new-job", 4, 0, false);
        // 別のジョブの置き場は見ない
        checkpoint(root, "ra-intake", "other", 9, 9_000, true);

        String path = EnvFactory.configuration(settings(root, "latest"), "ra-checks")
                .getString("execution.state-recovery.path", null);
        assertEquals(newest.toUri().toString().replaceAll("/$", ""), path);
    }

    @Test
    void latestWithoutAnyCheckpointStartsFresh(@TempDir Path root) {
        assertNull(EnvFactory.configuration(settings(root, "latest"), "ra-checks")
                .getString("execution.state-recovery.path", null));
    }

    @Test
    void explicitPathIsUsedAsIs(@TempDir Path root) {
        assertEquals("file:///checkpoints/ra-checks/abc/chk-7",
                EnvFactory.configuration(settings(root, "file:///checkpoints/ra-checks/abc/chk-7"), "ra-checks")
                        .getString("execution.state-recovery.path", null));
    }

    @Test
    void latestNeedsAFileStore() {
        JobSettings s = new JobSettings();
        s.checkpointDir = "s3://bucket/checkpoints";
        s.restorePath = "latest";
        assertThrows(IllegalArgumentException.class, () -> EnvFactory.configuration(s, "ra-checks"));
    }
}
