package racopilot.pipeline.common;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Comparator;
import java.util.Optional;
import java.util.stream.Stream;

/**
 * 残っているチェックポイントのうち最も新しいものを探す。
 * 埋め込み実行を止めて起動し直したとき、続きから始めるために使う。
 */
public final class CheckpointLocator {
    private CheckpointLocator() {}

    /** dir/<jobId>/chk-N/_metadata を探し、最も新しい chk-N を返す。 */
    public static Optional<Path> latest(Path jobCheckpointDir) {
        if (!Files.isDirectory(jobCheckpointDir)) {
            return Optional.empty();
        }
        try (Stream<Path> walk = Files.walk(jobCheckpointDir, 3)) {
            return walk.filter(p -> p.getFileName().toString().equals("_metadata"))
                    .filter(p -> p.getParent().getFileName().toString().startsWith("chk-"))
                    .max(Comparator.comparingLong(CheckpointLocator::modified))
                    .map(Path::getParent);
        } catch (IOException e) {
            return Optional.empty();
        }
    }

    private static long modified(Path p) {
        try {
            return Files.getLastModifiedTime(p).toMillis();
        } catch (IOException e) {
            return 0L;
        }
    }
}
