package seedschutz.mixin;

import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Redirect;
import seedschutz.Geheim;

/** Login and respawn send a hash of the seed (used for biome blending); send a random value instead. */
@Mixin(targets = "net.minecraft.server.level.ServerPlayer")
public class HashMixin {
    @Redirect(method = "createCommonSpawnInfo", require = 1, at = @At(value = "INVOKE",
            target = "Lnet/minecraft/world/level/biome/BiomeManager;obfuscateSeed(J)J"))
    private long seedschutz$hash(long seed) {
        return Geheim.HASH;
    }
}
