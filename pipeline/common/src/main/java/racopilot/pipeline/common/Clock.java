package racopilot.pipeline.common;

import java.io.Serializable;

/** 現在時刻。テストでは固定値に差し替える。 */
@FunctionalInterface
public interface Clock extends Serializable {
    long nowMs();

    Clock SYSTEM = System::currentTimeMillis;
}
