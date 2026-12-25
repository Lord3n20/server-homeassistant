package seedschutz;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.SecureRandom;

/** Random values that replace the world seed where clients could derive it; made once, kept in the config folder. */
public final class Geheim {
    public static final long HASH = lies("seedschutz-hash");
    public static final long SLIME = lies("seedschutz-slime");

    private static long lies(String name) {
        Path datei = Path.of("config", name);
        try {
            if (!Files.exists(datei)) {
                Files.createDirectories(datei.getParent());
                Files.writeString(datei, Long.toString(new SecureRandom().nextLong()));
            }
            return Long.parseLong(Files.readString(datei).trim());
        } catch (IOException e) {
            // without a stable value the protection must not silently fall back to the seed
            throw new UncheckedIOException(e);
        }
    }
}
