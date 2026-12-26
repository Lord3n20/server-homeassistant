package biomfix;

/**
 * Runs a palette write with antixray's scoped values bound to "no chunk packet". Antixray 1.4.17 reads them
 * unconditionally, so writing biomes elsewhere crashes the server ("ScopedValue not bound"). Without antixray
 * (or if it no longer has these fields) the write runs unchanged.
 */
public final class OhneAntixray {
    private static final ScopedValue<Object> INFO = field("PACKET_INFO");
    private static final ScopedValue<Object> INDEX = field("CHUNK_SECTION_INDEX");

    private OhneAntixray() {
    }

    public static void run(Runnable write) {
        if (INFO == null || INDEX == null || INFO.isBound()) {
            write.run();
        } else {
            ScopedValue.where(INFO, null).where(INDEX, 0).run(write);
        }
    }

    @SuppressWarnings("unchecked")
    private static ScopedValue<Object> field(String name) {
        try {
            return (ScopedValue<Object>) Class.forName("me.drex.antixray.common.util.Arguments").getField(name).get(null);
        } catch (ReflectiveOperationException e) {
            return null;
        }
    }
}
